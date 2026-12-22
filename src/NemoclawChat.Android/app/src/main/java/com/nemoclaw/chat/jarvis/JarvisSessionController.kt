package com.nemoclaw.chat.jarvis

import android.content.Context
import android.content.Intent
import androidx.core.content.ContextCompat
import com.nemoclaw.chat.AppSettings
import com.nemoclaw.chat.VoiceTurnController
import com.nemoclaw.chat.WaitingTonePlayer
import com.nemoclaw.chat.captureVoiceUtterance
import com.nemoclaw.chat.captureVoiceUtteranceFromPcm
import com.nemoclaw.chat.hasBluetoothCommunicationDevice
import com.nemoclaw.chat.loadVoiceProfile
import com.nemoclaw.chat.routeVoiceBluetooth
import com.nemoclaw.chat.synthesizeAndPlayVoiceStream
import com.nemoclaw.chat.transcribeVoiceFile
import com.nemoclaw.chat.stopVoiceForegroundService
import java.io.File
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.channels.BufferOverflow
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout

internal object JarvisSessionController {
    private val controllerScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val lifecycleMutex = Mutex()
    private val frameQueueMutex = Mutex()
    private val viewTransitionGeneration = AtomicLong(0L)
    private val speechMutex = Mutex()
    private val _state = MutableStateFlow(JarvisUiState())
    val state: StateFlow<JarvisUiState> = _state.asStateFlow()

    private var sessionJob: Job? = null
    @Volatile
    private var startupJob: Job? = null
    private var frameUploadJob: Job? = null
    private var frameUploadChannel: Channel<SampledFrame>? = null
    private var glassesAudioChannel: Channel<ByteArray>? = null
    private var glassesAudioJob: Job? = null
    private var speechJob: Job? = null
    private var modelStatusJob: Job? = null
    private var bargeInJob: Job? = null
    private var bargeInChannel: Channel<File>? = null
    private var waitingTone: WaitingTonePlayer? = null
    private var source: JarvisFrameSource? = null
    private var preferPhoneDebug = false
    private var audioOnlySession = false
    private var reconnectAttempts = 0
    private var api: JarvisGatewayApi? = null
    private var settings: AppSettings? = null
    private var apiKey: String? = null
    private var capabilities: JarvisCapabilities? = null
    private val speaking = AtomicBoolean(false)
    private val frameSampler = FrameSampler()
    private val rollingFrames = RollingFrameBuffer(3)
    private val lifecycle = JarvisLifecycleStateMachine()

    fun start(
        context: Context,
        settings: AppSettings,
        apiKey: String?,
        mode: JarvisInitiativeMode,
        objective: String,
        preferPhoneDebug: Boolean,
        audioOnly: Boolean = false
    ) {
        viewTransitionGeneration.incrementAndGet()
        if (_state.value.active) {
            _state.value = _state.value.copy(phase = JarvisPhase.STOPPING, visionActive = false)
        }
        startupJob?.cancel()
        val job = controllerScope.launch(start = CoroutineStart.LAZY) {
            lifecycleMutex.withLock {
                stopLocked(context.applicationContext, notifyGateway = true)
                startLocked(
                    context.applicationContext,
                    settings,
                    apiKey,
                    mode,
                    objective,
                    preferPhoneDebug,
                    audioOnly
                )
            }
        }
        startupJob = job
        job.invokeOnCompletion {
            if (startupJob === job) startupJob = null
        }
        job.start()
    }

    fun stop(context: Context) {
        viewTransitionGeneration.incrementAndGet()
        if (_state.value.active) {
            _state.value = _state.value.copy(phase = JarvisPhase.STOPPING, visionActive = false)
        }
        startupJob?.cancel()
        controllerScope.launch {
            lifecycleMutex.withLock { stopLocked(context.applicationContext, notifyGateway = true) }
        }
    }

    fun rejectStart(message: String) {
        viewTransitionGeneration.incrementAndGet()
        lifecycle.tryTransition(JarvisLifecycleEvent.FAILURE)
        _state.value = JarvisUiState(
            phase = JarvisPhase.ERROR,
            gatewayStatus = "Errore",
            error = message.take(500)
        )
    }

    fun serviceStartFailed(context: Context, error: Throwable) {
        viewTransitionGeneration.incrementAndGet()
        if (_state.value.active) {
            _state.value = _state.value.copy(phase = JarvisPhase.STOPPING, visionActive = false)
        }
        startupJob?.cancel()
        controllerScope.launch {
            lifecycleMutex.withLock {
                reportError(error)
                // Fallimento LOCALE (permesso notifiche): mai cancellare la
                // sessione sul gateway per questo.
                stopLocked(context.applicationContext, notifyGateway = false, preserveError = true)
            }
        }
    }

    suspend fun stopAndJoin(context: Context) {
        viewTransitionGeneration.incrementAndGet()
        if (_state.value.active) {
            _state.value = _state.value.copy(phase = JarvisPhase.STOPPING, visionActive = false)
        }
        startupJob?.cancel()
        lifecycleMutex.withLock { stopLocked(context.applicationContext, notifyGateway = true) }
    }

    fun pauseView(context: Context) = updateView(context, paused = true)
    fun resumeView(context: Context) = updateView(context, paused = false)

    fun setMode(context: Context, mode: JarvisInitiativeMode) {
        controllerScope.launch {
            val sessionId = _state.value.sessionId ?: return@launch
            val gateway = api ?: return@launch
            runCatching { gateway.patchSession(sessionId, mode = mode) }
                .onSuccess {
                    if (_state.value.sessionId != sessionId || !_state.value.active) return@onSuccess
                    _state.value = _state.value.copy(initiativeMode = mode, error = null)
                    refreshNotification(context)
                }
                .onFailure {
                    if (_state.value.sessionId == sessionId) reportError(it)
                }
        }
    }

    fun sendFeedback(helpful: Boolean) {
        val pending = _state.value
        val sessionId = pending.sessionId ?: return
        val eventId = pending.lastInterventionEventId ?: return
        if (pending.feedbackStatus != null) return
        _state.value = pending.copy(feedbackStatus = "Invio feedback...")
        controllerScope.launch {
            val gateway = api
            if (gateway == null) {
                clearPendingFeedback(sessionId, eventId)
                return@launch
            }
            runCatching { gateway.sendFeedback(sessionId, eventId, helpful) }
                .onSuccess {
                    if (_state.value.sessionId != sessionId ||
                        _state.value.lastInterventionEventId != eventId
                    ) return@onSuccess
                    _state.value = _state.value.copy(
                        feedbackStatus = if (helpful) "Segnalato come utile" else "Segnalato come non utile",
                        error = null
                    )
                }
                .onFailure {
                    clearPendingFeedback(sessionId, eventId)
                    if (_state.value.sessionId == sessionId) reportError(it)
                }
        }
    }

    private suspend fun startLocked(
        context: Context,
        configuredSettings: AppSettings,
        configuredApiKey: String?,
        mode: JarvisInitiativeMode,
        objective: String,
        preferPhoneDebug: Boolean,
        audioOnly: Boolean
    ) {
        lifecycle.tryTransition(JarvisLifecycleEvent.START_REQUESTED)
        _state.value = JarvisUiState(
            phase = JarvisPhase.CONNECTING,
            initiativeMode = mode,
            objective = objective,
            gatewayStatus = "Connessione...",
            deviceStatus = "Rilevamento...",
            audioRoute = "Telefono"
        )
        settings = configuredSettings
        apiKey = configuredApiKey
        waitingTone = WaitingTonePlayer(context.applicationContext)
        bargeInChannel = Channel(capacity = 1, onBufferOverflow = BufferOverflow.DROP_OLDEST)
        try {
            val gateway = JarvisGatewayApi(configuredSettings.gatewayUrl, configuredApiKey)
            api = gateway
            // Jarvis owns the microphone/audio route for its lifetime.
            VoiceTurnController.interrupt()
            stopVoiceForegroundService(context)
            // DAT camera sessions can be ended by the glasses when HFP/SCO owns their
            // Bluetooth link. La rotta audio viene scelta dopo l'apertura della
            // sorgente: occhiali (visione DAT) o occhiali (microfono BT) + telefono.
            routeVoiceBluetooth(context, false)
            // Must happen synchronously before the first network suspension, but
            // only after local validation and runtime permissions have succeeded.
            startService(context)
            val remoteCapabilities = gateway.capabilities()
            check(remoteCapabilities.enabled) { "Jarvis Mode non abilitato sul gateway." }
            if (!audioOnly) {
                check(remoteCapabilities.vision) { "Visione Jarvis non disponibile sul gateway." }
            }
            capabilities = remoteCapabilities
            audioOnlySession = audioOnly
            val remote = gateway.createSession(mode, objective, audioOnly)
            val initialStatus = remote.modelStatus
            _state.value = _state.value.copy(
                sessionId = remote.id,
                modelPhase = initialStatus?.phase,
                modelBackend = initialStatus?.backend,
                modelElapsedS = initialStatus?.elapsedS ?: 0,
                modelError = initialStatus?.error
            )
            var deviceLabel = "Solo voce (fotocamera spenta)"
            var audioRouteLabel = "Microfono telefono"
            if (audioOnly) {
                // Solo voce: la sessione DAT degli occhiali NON viene aperta, quindi
                // il LED della fotocamera resta spento. Gli occhiali si usano come
                // normale auricolare Bluetooth (microfono + audio via HFP).
                routeVoiceBluetooth(context, true)
                audioRouteLabel = if (hasBluetoothCommunicationDevice(context)) {
                    "Microfono occhiali (Bluetooth)"
                } else {
                    "Microfono telefono (Bluetooth degli occhiali non disponibile)"
                }
            } else {
                val uploadChannel = Channel<SampledFrame>(
                    capacity = 1,
                    onBufferOverflow = BufferOverflow.DROP_OLDEST
                )
                frameUploadChannel = uploadChannel
                startFrameUploader(gateway, remote.id, uploadChannel)
                val frameSource = openFrameSource(context, preferPhoneDebug)
                deviceLabel = frameSource.label
                // Il DAT espone solo la telecamera e il Bluetooth degli occhiali
                // spegnerebbe la sessione DAT: il microfono resta quello del telefono.
                routeVoiceBluetooth(context, false)
                audioRouteLabel = if (frameSource.providesAudio) "Microfono occhiali (DAT)" else "Microfono telefono"
            }
            reconnectAttempts = 0
            lifecycle.tryTransition(JarvisLifecycleEvent.LISTENING_READY)
            _state.value = _state.value.copy(
                phase = JarvisPhase.ACTIVE,
                active = true,
                sessionId = remote.id,
                initiativeMode = remote.mode,
                visionActive = !audioOnly && !remote.viewPaused,
                audioOnly = audioOnly,
                deviceStatus = deviceLabel,
                audioRoute = audioRouteLabel,
                gatewayStatus = "Raggiungibile",
                singleModel = remoteCapabilities.singleModel,
                fastModelAvailable = remoteCapabilities.fastModelConfigured,
                reasoningModelAvailable = remoteCapabilities.reasoningModelConfigured,
                error = null
            )
            sessionJob = controllerScope.launch {
                launch { eventLoop(context, gateway, remote.id, configuredSettings, configuredApiKey) }
                launch { voiceLoop(context, gateway, remote.id, configuredSettings, configuredApiKey) }
            }
            startModelStatusPolling(gateway, remote.id)
            refreshNotification(context)
        } catch (error: Throwable) {
            if (error is CancellationException) {
                withContext(NonCancellable) {
                    stopLocked(context, notifyGateway = true)
                }
                throw error
            }
            reportError(error)
            stopLocked(context, notifyGateway = true, preserveError = true)
        }
    }

    /** Apre la sorgente visione con retry: un paio di occhiali lento o un
     *  hiccup DAT non deve chiudere tutta la modalita' Jarvis. */
    private suspend fun openFrameSource(
        context: Context,
        preferPhoneDebug: Boolean
    ): JarvisFrameSource {
        this.preferPhoneDebug = preferPhoneDebug
        var lastError: Throwable? = null
        for (attempt in 0 until FRAME_SOURCE_MAX_ATTEMPTS) {
            if (attempt > 0) {
                _state.value = _state.value.copy(
                    deviceStatus = "Visione non pronta, nuovo tentativo (${attempt + 1}/$FRAME_SOURCE_MAX_ATTEMPTS)...",
                    visionActive = false
                )
                delay(FRAME_SOURCE_RETRY_DELAY_MILLIS * attempt)
            }
            val candidate = JarvisFrameSourceFactory.create(context, preferPhoneDebug)
            attachAudio(candidate)
            try {
                withTimeout(FRAME_SOURCE_START_TIMEOUT_MILLIS) {
                    candidate.start(
                        onFrame = { jpeg, capturedAt -> acceptFrame(jpeg, capturedAt) },
                        onError = { frameError -> onFrameSourceLost(context, candidate, frameError) }
                    )
                }
                source = candidate
                frameSampler.reset()
                rollingFrames.clear()
                return candidate
            } catch (cancelled: CancellationException) {
                runCatching { candidate.stop() }
                detachAudio()
                throw cancelled
            } catch (error: Throwable) {
                lastError = error
                runCatching { candidate.stop() }
                detachAudio()
                _state.value = _state.value.copy(error = error.message?.take(300))
            }
        }
        throw lastError ?: IllegalStateException("Visione non disponibile.")
    }

    /** Scollegamento a sessione attiva: un tentativo di riconnessione, poi
     *  si ferma con un errore chiaro invece di restare in silenzio. */
    private fun onFrameSourceLost(context: Context, failed: JarvisFrameSource, error: Throwable) {
        controllerScope.launch {
            lifecycleMutex.withLock {
                if (failed !== source || _state.value.sessionId == null) return@withLock
                source = null
                runCatching { failed.stop() }
                // Un calo della visione e' recuperabile: niente FAILURE nel
                // lifecycle, solo stato visibile e un tentativo di rientro.
                _state.value = _state.value.copy(
                    visionActive = false,
                    deviceStatus = "Riconnessione occhiali...",
                    error = error.message?.take(300)
                )
                if (reconnectAttempts >= FRAME_SOURCE_RECONNECT_ATTEMPTS) {
                    reportError(IllegalStateException("Visione non disponibile: fermo Jarvis. Riprova quando gli occhiali sono connessi."))
                    stopLocked(context, notifyGateway = true, preserveError = true)
                    return@withLock
                }
                reconnectAttempts++
                delay(FRAME_SOURCE_RETRY_DELAY_MILLIS)
                val candidate = JarvisFrameSourceFactory.create(context, preferPhoneDebug)
                attachAudio(candidate)
                val recovered = try {
                    withTimeout(FRAME_SOURCE_START_TIMEOUT_MILLIS) {
                        candidate.start(
                            onFrame = { jpeg, capturedAt -> acceptFrame(jpeg, capturedAt) },
                            onError = { frameError -> onFrameSourceLost(context, candidate, frameError) }
                        )
                    }
                    true
                } catch (cancelled: CancellationException) {
                    runCatching { candidate.stop() }
                    detachAudio()
                    throw cancelled
                } catch (retryError: Throwable) {
                    runCatching { candidate.stop() }
                    detachAudio()
                    reportError(retryError)
                    false
                }
                if (!recovered) {
                    if (_state.value.sessionId != null) {
                        stopLocked(context, notifyGateway = true, preserveError = true)
                    }
                    return@withLock
                }
                source = candidate
                frameSampler.reset()
                rollingFrames.clear()
                _state.value = _state.value.copy(
                    visionActive = true,
                    deviceStatus = candidate.label,
                    phase = JarvisPhase.ACTIVE,
                    error = null
                )
                refreshNotification(context)
            }
        }
    }

    private fun attachAudio(frameSource: JarvisFrameSource) {
        glassesAudioJob?.cancel()
        glassesAudioChannel?.close()
        glassesAudioJob = null
        glassesAudioChannel = null
        if (!frameSource.providesAudio) return
        val channel = Channel<ByteArray>(capacity = 128, onBufferOverflow = BufferOverflow.DROP_OLDEST)
        glassesAudioChannel = channel
        glassesAudioJob = controllerScope.launch {
            frameSource.audioFrames?.collect { pcm -> channel.trySend(pcm) }
        }
    }

    private fun detachAudio() {
        glassesAudioJob?.cancel()
        glassesAudioJob = null
        glassesAudioChannel?.close()
        glassesAudioChannel = null
    }

    private suspend fun acceptFrame(
        jpeg: ByteArray,
        capturedAtMillis: Long
    ) {
        if (!_state.value.active || !_state.value.visionActive) return
        val limit = capabilities?.maxFrameBytes ?: 1_000_000
        if (jpeg.isEmpty() || jpeg.size > limit) {
            if (jpeg.size > limit) reportError(IllegalArgumentException("Frame oltre il limite gateway ($limit byte)."))
            return
        }
        val signature = perceptualSignature(jpeg)
        frameQueueMutex.withLock {
            if (!_state.value.active || !_state.value.visionActive) return@withLock
            if (!frameSampler.shouldAccept(capturedAtMillis, signature)) return@withLock
            val frame = SampledFrame(jpeg, capturedAtMillis, signature)
            rollingFrames.add(frame)
            if (frameUploadChannel?.trySend(frame)?.isSuccess == true) {
                lifecycle.tryTransition(JarvisLifecycleEvent.FRAME_OBSERVED)
            }
        }
    }

    private suspend fun eventLoop(
        context: Context,
        gateway: JarvisGatewayApi,
        sessionId: String,
        configuredSettings: AppSettings,
        configuredApiKey: String?
    ) {
        var lastEventId: String? = null
        while (currentCoroutineContext().isActive && _state.value.sessionId == sessionId) {
            try {
                gateway.events(sessionId, lastEventId).collect { event ->
                    lastEventId = event.id ?: lastEventId
                    when (event.type) {
                        "observer.result" -> {
                            lifecycle.tryTransition(JarvisLifecycleEvent.OBSERVATION_COMPLETE)
                            _state.value = _state.value.copy(
                                lastObservation = event.observation,
                                situation = event.situation,
                                currentModel = modelLabel("observer"),
                                lastLatencyMs = event.totalLatencyMs,
                                error = null
                            )
                        }
                        "assistant.thinking" -> _state.value = _state.value.copy(currentModel = modelLabel("observer"))
                        "assistant.escalating" -> {
                            lifecycle.tryTransition(JarvisLifecycleEvent.ESCALATION_REQUIRED)
                            _state.value = _state.value.copy(currentModel = modelLabel("reasoning"))
                        }
                        "memory.summary" -> _state.value = _state.value.copy(
                            shortTermSummary = event.summary,
                            conversationTopic = event.topic,
                            awaitingFollowup = event.openLoop
                        )
                        "assistant.speak" -> if (event.autonomous && !event.text.isNullOrBlank()) {
                            if (event.route != "system" && event.route != "thinking") {
                                appendChat("assistant", event.text)
                            }
                            lifecycle.tryTransition(JarvisLifecycleEvent.RESPONSE_READY)
                            _state.value = _state.value.copy(
                                lastInterventionText = event.text,
                                lastInterventionEventId = event.id,
                                feedbackStatus = null
                            )
                            speechJob?.cancelAndJoin()
                            speechJob = controllerScope.launch {
                                speak(context, gateway, sessionId, configuredSettings, configuredApiKey, event.text)
                            }
                        }
                        "feedback.updated" -> _state.value = _state.value.copy(
                            feedbackStatus = "Feedback acquisito"
                        )
                        "model.loading" -> _state.value = _state.value.copy(
                            modelPhase = "loading",
                            modelElapsedS = 0,
                            modelError = null
                        )
                        "model.ready" -> _state.value = _state.value.copy(
                            modelPhase = "ready",
                            modelError = null
                        )
                        "model.failed" -> _state.value = _state.value.copy(
                            modelPhase = "error",
                            modelError = event.modelError ?: "Caricamento del modello fallito."
                        )
                        "session.updated" -> {
                            val nextMode = event.mode?.let { JarvisInitiativeMode.fromWire(it) }
                            _state.value = _state.value.copy(
                                initiativeMode = nextMode ?: _state.value.initiativeMode,
                                phase = if (event.status == "paused") JarvisPhase.PAUSED else _state.value.phase
                            )
                        }
                        "session.paused" -> _state.value = _state.value.copy(phase = JarvisPhase.PAUSED, visionActive = false)
                        "session.error" -> _state.value = _state.value.copy(
                            error = listOfNotNull(event.errorCode, event.errorMessage).joinToString(": ")
                        )
                    }
                    refreshNotification(context)
                }
                // A proxy or gateway may close an SSE response cleanly. Without
                // a delay this loop would reconnect continuously and drain CPU/network.
                if (currentCoroutineContext().isActive && _state.value.sessionId == sessionId) {
                    _state.value = _state.value.copy(gatewayStatus = "Riconnessione SSE...")
                    delay(1_000)
                }
            } catch (error: Throwable) {
                if (error is CancellationException) throw error
                _state.value = _state.value.copy(gatewayStatus = "Riconnessione SSE...")
                delay(1_000)
            }
        }
    }

    private fun appendChat(role: String, text: String) {
        val clean = text.trim()
        if (clean.isBlank()) return
        val current = _state.value
        _state.value = current.copy(
            conversation = (current.conversation + JarvisChatEntry(role, clean)).takeLast(40)
        )
    }

    private suspend fun voiceLoop(
        context: Context,
        gateway: JarvisGatewayApi,
        sessionId: String,
        configuredSettings: AppSettings,
        configuredApiKey: String?
    ) {
        while (currentCoroutineContext().isActive && _state.value.sessionId == sessionId) {
            if (speaking.get()) {
                delay(100)
                continue
            }
            val bargeRecording = bargeInChannel?.tryReceive()?.getOrNull()
            val fromBarge = bargeRecording != null
            var recording: File? = bargeRecording
            try {
                if (recording == null) {
                    val capture = controllerScope.async {
                        val glasses = glassesAudioChannel
                        if (glasses != null) {
                            captureVoiceUtteranceFromPcm(context, frames = glasses)
                        } else {
                            captureVoiceUtterance(context)
                        }
                    }
                    VoiceTurnController.job = capture
                    recording = capture.await()
                    if (VoiceTurnController.job === capture) VoiceTurnController.job = null
                }
                if (recording == null) continue
                waitingTone?.start()
                val transcript = transcribeVoiceFile(
                    configuredSettings,
                    configuredApiKey,
                    recording,
                    beamSize = JARVIS_STT_BEAM_SIZE
                )
                if (transcript.isBlank()) continue
                lifecycle.tryTransition(JarvisLifecycleEvent.PROCESSING_STARTED)
                val turn = gateway.sendTurn(sessionId, transcript, barge = fromBarge)
                if (turn.ignored) {
                    lifecycle.tryTransition(JarvisLifecycleEvent.OBSERVATION_COMPLETE)
                    continue
                }
                _state.value = _state.value.copy(
                    transcript = transcript,
                    currentModel = modelLabel(turn.route),
                    lastLatencyMs = turn.totalLatencyMs
                )
                if (turn.text.isNotBlank()) {
                    appendChat("user", transcript)
                    appendChat("assistant", turn.text)
                    lifecycle.tryTransition(JarvisLifecycleEvent.RESPONSE_READY)
                    speak(context, gateway, sessionId, configuredSettings, configuredApiKey, turn.text)
                } else {
                    lifecycle.tryTransition(JarvisLifecycleEvent.OBSERVATION_COMPLETE)
                }
            } catch (error: Throwable) {
                if (error is CancellationException) {
                    if (!currentCoroutineContext().isActive) throw error
                } else {
                    reportError(error)
                    delay(1_000)
                }
            } finally {
                waitingTone?.stop()
                recording?.delete()
            }
        }
    }

    private suspend fun speak(
        context: Context,
        gateway: JarvisGatewayApi,
        sessionId: String,
        configuredSettings: AppSettings,
        configuredApiKey: String?,
        text: String
    ) = speechMutex.withLock {
        if (_state.value.sessionId != sessionId) return@withLock
        speaking.set(true)
        VoiceTurnController.job?.cancel()
        runCatching { gateway.patchSession(sessionId, speaking = true) }
        val profile = loadVoiceProfile(context, configuredSettings.activeProjectId)
        var speechJob: Job? = null
        var bargeJob: Job? = null
        val bargeTriggered = AtomicBoolean(false)
        try {
            speechJob = controllerScope.launch {
                synthesizeAndPlayVoiceStream(
                    context,
                    configuredSettings,
                    configuredApiKey,
                    text,
                    profile.voice,
                    profile.speed.toDouble()
                ) {
                    if (bargeJob == null && bargeInChannel != null) {
                        val glasses = glassesAudioChannel
                        bargeJob = controllerScope.launch {
                            val file = if (glasses != null) {
                                captureVoiceUtteranceFromPcm(
                                    context,
                                    sensitivity = 1.4f,
                                    frames = glasses,
                                    onSpeechStarted = {
                                        bargeTriggered.set(true)
                                        speechJob?.cancel()
                                    }
                                )
                            } else {
                                captureVoiceUtterance(
                                    context,
                                    sensitivity = 1.4f,
                                    onSpeechStarted = {
                                        bargeTriggered.set(true)
                                        speechJob?.cancel()
                                    }
                                )
                            }
                            if (file != null) {
                                val sent = bargeInChannel?.trySend(file)?.isSuccess == true
                                if (!sent) file.delete()
                            }
                        }
                        bargeInJob = bargeJob
                    }
                    waitingTone?.stop()
                    _state.value = _state.value.copy(currentModel = "TTS")
                }
            }
            speechJob.join()
            val barge = bargeJob
            if (barge != null) {
                if (bargeTriggered.get()) {
                    barge.join()
                } else if (barge.isActive) {
                    barge.cancel()
                }
            }
        } finally {
            if (speechJob?.isActive == true) speechJob.cancel()
            bargeInJob = null
            runCatching { gateway.patchSession(sessionId, speaking = false) }
            speaking.set(false)
            lifecycle.tryTransition(JarvisLifecycleEvent.SPEECH_COMPLETE)
        }
    }

    private fun updateView(context: Context, paused: Boolean) {
        if (audioOnlySession) return
        val requested = _state.value
        val sessionId = requested.sessionId ?: return
        val generation = viewTransitionGeneration.incrementAndGet()
        if (paused) {
            _state.value = _state.value.copy(phase = JarvisPhase.PAUSED, visionActive = false, error = null)
            refreshNotification(context)
        }
        controllerScope.launch {
            lifecycleMutex.withLock {
                if (_state.value.sessionId != sessionId) return@withLock
                val gateway = api ?: return@withLock
                val frameSource = source ?: return@withLock
                val uploadChannel = frameUploadChannel ?: return@withLock
                applyJarvisVisionTransition(
                    paused = paused,
                    currentState = { _state.value },
                    updateState = { _state.value = it },
                    isCurrentSession = {
                        _state.value.sessionId == sessionId &&
                            _state.value.active &&
                            _state.value.phase != JarvisPhase.STOPPING &&
                            viewTransitionGeneration.get() == generation
                    },
                    pauseSource = { frameSource.pause() },
                    resumeSource = { frameSource.resume() },
                    stopUploader = {
                        frameUploadJob?.cancelAndJoin()
                        frameUploadJob = null
                    },
                    startUploader = { startFrameUploader(gateway, sessionId, uploadChannel) },
                    clearPendingFrames = {
                        frameQueueMutex.withLock {
                            val channel = frameUploadChannel
                            while (channel?.tryReceive()?.isSuccess == true) Unit
                            rollingFrames.clear()
                            frameSampler.reset()
                        }
                    },
                    patchGateway = {
                        gateway.patchSession(
                            sessionId,
                            viewPaused = paused,
                            status = if (paused) "paused" else "active"
                        )
                    },
                    onError = { reportError(it) }
                )
                if (_state.value.sessionId == sessionId) refreshNotification(context)
            }
        }
    }

    /** Tiene la UI aggiornata sul caricamento del modello (Qwen4 vs flash)
     *  anche quando nessun evento sta arrivando: polling leggero sulla
     *  sessione finche' lo stato non e' pronto o in errore. */
    private fun startModelStatusPolling(gateway: JarvisGatewayApi, sessionId: String) {
        modelStatusJob?.cancel()
        modelStatusJob = controllerScope.launch {
            while (currentCoroutineContext().isActive && _state.value.sessionId == sessionId) {
                val phase = _state.value.modelPhase
                if (phase == "ready" || phase == "error" || phase == "idle") return@launch
                delay(4_000)
                if (_state.value.sessionId != sessionId) return@launch
                runCatching { gateway.fetchSession(sessionId) }
                    .onSuccess { remote ->
                        val status = remote.modelStatus ?: return@onSuccess
                        if (_state.value.sessionId != sessionId) return@onSuccess
                        _state.value = _state.value.copy(
                            modelPhase = status.phase,
                            modelBackend = status.backend,
                            modelElapsedS = status.elapsedS,
                            modelError = status.error
                        )
                    }
            }
        }
    }

    private fun startFrameUploader(
        gateway: JarvisGatewayApi,
        sessionId: String,
        channel: Channel<SampledFrame>
    ) {
        frameUploadJob = controllerScope.launch {
            for (frame in channel) {
                val activeState = _state.value
                if (!activeState.active || !activeState.visionActive || activeState.sessionId != sessionId) continue
                lifecycle.tryTransition(JarvisLifecycleEvent.PROCESSING_STARTED)
                try {
                    gateway.uploadFrame(sessionId, frame.jpeg, frame.capturedAtMillis)
                } catch (cancelled: CancellationException) {
                    if (!currentCoroutineContext().isActive) throw cancelled
                    reportError(cancelled)
                } catch (error: Exception) {
                    if (currentCoroutineContext().isActive) reportError(error)
                }
            }
        }
    }

    private suspend fun stopLocked(
        context: Context,
        notifyGateway: Boolean,
        preserveError: Boolean = false
    ) {
        viewTransitionGeneration.incrementAndGet()
        val old = _state.value
        lifecycle.tryTransition(JarvisLifecycleEvent.STOP_REQUESTED)
        if (old.active) _state.value = old.copy(phase = JarvisPhase.STOPPING, visionActive = false)
        VoiceTurnController.interrupt()
        frameUploadChannel?.close()
        frameUploadChannel = null
        frameUploadJob?.cancelAndJoin()
        frameUploadJob = null
        glassesAudioJob?.cancelAndJoin()
        glassesAudioJob = null
        glassesAudioChannel?.close()
        glassesAudioChannel = null
        speechJob?.cancelAndJoin()
        speechJob = null
        modelStatusJob?.cancelAndJoin()
        modelStatusJob = null
        bargeInJob?.cancelAndJoin()
        bargeInJob = null
        bargeInChannel?.close()
        bargeInChannel = null
        sessionJob?.cancelAndJoin()
        sessionJob = null
        waitingTone?.release()
        waitingTone = null
        runCatching { source?.stop() }
        source = null
        reconnectAttempts = 0
        audioOnlySession = false
        routeVoiceBluetooth(context, false)
        val sessionId = old.sessionId
        if (notifyGateway && !sessionId.isNullOrBlank()) runCatching { api?.deleteSession(sessionId) }
        speaking.set(false)
        frameQueueMutex.withLock {
            frameSampler.reset()
            rollingFrames.clear()
        }
        api = null
        settings = null
        apiKey = null
        capabilities = null
        val retainedError = if (preserveError) _state.value.error else null
        lifecycle.tryTransition(JarvisLifecycleEvent.STOPPED)
        _state.value = JarvisUiState(error = retainedError, phase = if (retainedError == null) JarvisPhase.IDLE else JarvisPhase.ERROR)
        stopService(context)
    }

    private fun reportError(error: Throwable) {
        if (error is CancellationException) return
        lifecycle.tryTransition(JarvisLifecycleEvent.FAILURE)
        _state.value = _state.value.copy(
            error = error.message?.take(500) ?: error.javaClass.simpleName,
            gatewayStatus = if (_state.value.active) _state.value.gatewayStatus else "Errore"
        )
    }

    private fun clearPendingFeedback(sessionId: String, eventId: String) {
        val current = _state.value
        if (current.sessionId == sessionId &&
            current.lastInterventionEventId == eventId &&
            current.feedbackStatus == "Invio feedback..."
        ) {
            _state.value = current.copy(feedbackStatus = null)
        }
    }

    private fun modelLabel(route: String): String = if (capabilities?.singleModel != false) {
        "Modello principale"
    } else if (route == "fast" || route == "observer") {
        "Osservatore rapido"
    } else {
        "Modello ragionante"
    }

    private fun startService(context: Context) {
        ContextCompat.startForegroundService(context, Intent(context, JarvisSessionService::class.java))
    }

    private fun stopService(context: Context) {
        context.stopService(Intent(context, JarvisSessionService::class.java))
    }

    private fun refreshNotification(context: Context) {
        context.startService(Intent(context, JarvisSessionService::class.java).setAction(JarvisSessionService.ACTION_REFRESH))
    }

    // DAT readiness includes registration, device-link stabilization and STREAMING confirmation.
    // Keep controller deadline above their bounded total so source cleanup returns its own reason.
    private const val FRAME_SOURCE_START_TIMEOUT_MILLIS = 60_000L
    private const val FRAME_SOURCE_MAX_ATTEMPTS = 3
    private const val FRAME_SOURCE_RECONNECT_ATTEMPTS = 2
    private const val FRAME_SOURCE_RETRY_DELAY_MILLIS = 3_000L
    private const val JARVIS_STT_BEAM_SIZE = 1
}
