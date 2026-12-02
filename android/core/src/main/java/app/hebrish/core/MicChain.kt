package app.hebrish.core

import android.content.Context
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.os.Build
import java.util.concurrent.ConcurrentHashMap
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.log10
import kotlin.math.pow
import kotlin.math.sin

/**
 * Mic tuning (2026-12-02): the phone's counterpart of the desktop's ASR Mic (ASR Mic Tuner's
 * "Dictation standard, low CPU" chain: high-pass → noise reduction → auto gain → limiter). Android
 * has no third-party virtual microphone, so the chain runs inside the app on the PCM the [Recorder]
 * captures, before it reaches the model. That covers every app the voice keyboard and floating mic
 * type into.
 *
 * - **Source:** with tuning on, `MediaRecorder.AudioSource.UNPROCESSED` when the phone reports
 *   `AudioManager.PROPERTY_SUPPORT_AUDIO_SOURCE_UNPROCESSED` (not for Bluetooth, whose SCO route is
 *   built for the voice sources), else `VOICE_RECOGNITION` as before.
 * - **No Android AGC on top:** the app never attaches `AutomaticGainControl`; a second gain stage
 *   would fight this one. Android's `NoiseSuppressor` is attached only when the user picks Noise
 *   reduction "Light" (off by default), because Android has no RNNoise in this build.
 * - **High-pass:** 4th-order Butterworth (two biquads, 24 dB/octave), [Settings.highPassHz].
 * - **Auto gain:** speech-gated, slow. Judges the 95th percentile of 25 ms block peaks of speech
 *   (gate: [Gate]) over the last [GAIN_WINDOW_S] of speech, aims it at [Settings.targetDb], moves
 *   at most [SLEW_DB_S] dB/s ([SLEW_FAR_DB_S] when more than [FAR_DB] off), only during speech
 *   (it holds in pauses, so the room is not pumped up), within [Settings.maxGainDb] of boost and
 *   [MAX_CUT_DB] of cut. The gain reached is remembered per mic for the next take (process only).
 * - **Limiter:** ceiling [LIMIT_DB], instant attack, 100 ms release.
 *
 * Pure Kotlin apart from [settings], [unprocessedSupported] and [deviceKey]; the DSP is unit-tested.
 */
object MicChain {
    const val RATE = Transcriber.SAMPLE_RATE
    /** 25 ms analysis block, the desktop's CHUNK_MS. */
    const val BLOCK = RATE / 40
    const val LIMIT_DB = -3f                    // desktop limiter default ceiling
    const val MAX_CUT_DB = 12f                  // desktop autogain max_cut
    const val GAIN_WINDOW_S = 10f               // speech judged by auto gain
    const val GAIN_MIN_SPEECH_S = 1f            // before the first move
    const val DEADBAND_DB = 3f                  // desktop AUTO_DEADBAND_DB
    const val FAR_DB = 8f                       // desktop AUTO_FAR_DB
    const val SLEW_DB_S = 3f
    const val SLEW_FAR_DB_S = 6f
    val HIGH_PASS_CHOICES = intArrayOf(0, 60, 80, 100, 120)

    /** The options, persisted in the app's "prefs" SharedPreferences. Defaults: the desktop low-CPU chain, less RNNoise. */
    data class Settings(
        val on: Boolean = true,
        val highPassHz: Int = 80,               // desktop highpass default
        val autoGain: Boolean = true,
        val targetDb: Int = -10,                // desktop CALIB_TARGET_PEAK_DB (speech peaks)
        val maxGainDb: Int = 24,                // ceiling on the boost
        val limiter: Boolean = true,
        /** 0 off, 1 light (Android's NoiseSuppressor). A stronger level waits for RNNoise in the build. */
        val noiseReduction: Int = 0,
        val quietWarning: Boolean = true,
    )

    private fun sp(ctx: Context) = ctx.getSharedPreferences("prefs", Context.MODE_PRIVATE)

    fun settings(ctx: Context): Settings {
        val p = sp(ctx)
        val d = Settings()
        return Settings(
            on = p.getBoolean("mic_chain", d.on),
            highPassHz = p.getInt("mic_chain_hpf", d.highPassHz),
            autoGain = p.getBoolean("mic_chain_agc", d.autoGain),
            targetDb = p.getInt("mic_chain_target", d.targetDb),
            maxGainDb = p.getInt("mic_chain_max_gain", d.maxGainDb),
            limiter = p.getBoolean("mic_chain_limiter", d.limiter),
            noiseReduction = p.getInt("mic_chain_nr", d.noiseReduction),
            quietWarning = p.getBoolean("mic_quiet_warning", d.quietWarning),
        )
    }

    fun save(ctx: Context, s: Settings) = sp(ctx).edit()
        .putBoolean("mic_chain", s.on)
        .putInt("mic_chain_hpf", s.highPassHz)
        .putBoolean("mic_chain_agc", s.autoGain)
        .putInt("mic_chain_target", s.targetDb.coerceIn(-24, -6))
        .putInt("mic_chain_max_gain", s.maxGainDb.coerceIn(0, 36))
        .putBoolean("mic_chain_limiter", s.limiter)
        .putInt("mic_chain_nr", s.noiseReduction.coerceIn(0, 1))
        .putBoolean("mic_quiet_warning", s.quietWarning)
        .apply()

    fun update(ctx: Context, change: (Settings) -> Settings) = save(ctx, change(settings(ctx)))

    fun reset(ctx: Context) = save(ctx, Settings())

    /** The phone says it can record with no processing at all (API 24+). */
    fun unprocessedSupported(ctx: Context): Boolean = Build.VERSION.SDK_INT >= 24 && runCatching {
        (ctx.getSystemService(Context.AUDIO_SERVICE) as AudioManager)
            .getProperty(AudioManager.PROPERTY_SUPPORT_AUDIO_SOURCE_UNPROCESSED) == "true"
    }.getOrDefault(false)

    /** Identifies a mic across reconnects (ids change): type and product name. "builtin" when unknown. */
    fun deviceKey(d: AudioDeviceInfo?): String =
        if (d == null || Build.VERSION.SDK_INT < 23) "builtin" else "${d.type}:${d.productName}"

    fun db(x: Float): Float = if (x <= 1e-6f) -120f else 20f * log10(x)
    fun lin(db: Float): Float = 10f.pow(db / 20f)

    /** Last auto gain per mic ([deviceKey]), so the next take starts where this one ended. */
    private val lastGain = ConcurrentHashMap<String, Float>()

    /** Forget remembered gains (tests; and a settings reset). */
    fun forgetGains() = lastGain.clear()

    /** One biquad, direct form I, coefficients normalised by a0. */
    class Biquad(private val b0: Float, private val b1: Float, private val b2: Float, private val a1: Float, private val a2: Float) {
        private var x1 = 0f; private var x2 = 0f; private var y1 = 0f; private var y2 = 0f
        fun run(x: Float): Float {
            val y = b0 * x + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
            x2 = x1; x1 = x; y2 = y1; y1 = y
            return y
        }

        companion object {
            /** RBJ cookbook high-pass. */
            fun highPass(hz: Float, q: Float, rate: Int = RATE): Biquad {
                val w = 2.0 * Math.PI * hz / rate
                val alpha = sin(w) / (2 * q)
                val c = cos(w)
                val a0 = 1 + alpha
                return Biquad(((1 + c) / 2 / a0).toFloat(), (-(1 + c) / a0).toFloat(), ((1 + c) / 2 / a0).toFloat(),
                    (-2 * c / a0).toFloat(), ((1 - alpha) / a0).toFloat())
            }
        }
    }

    /**
     * Speech gate on 25 ms block peaks, as the desktop watcher: a block is speech when its peak is at
     * least [OVER_NOISE_DB] above the noise (10th percentile of the last [NOISE_S] of blocks) and above
     * [FLOOR_DB] (desktop WATCH_GATE_FLOOR_DB, low so a far-too-quiet mic still registers).
     */
    class Gate {
        private val hist = FloatArray((NOISE_S * 40).toInt())
        private var n = 0
        private var i = 0
        private var t = 0
        var noiseDb = -120f
            private set

        fun speech(peakDb: Float): Boolean {
            hist[i] = peakDb
            i = (i + 1) % hist.size
            if (n < hist.size) n++
            if (t++ % 4 == 0) {   // the noise moves slowly: re-sort every 100 ms
                val s = hist.copyOf(n).also { it.sort() }
                noiseDb = s[(n - 1) / 10]
            }
            return peakDb >= maxOf(FLOOR_DB, noiseDb + OVER_NOISE_DB)
        }

        companion object {
            const val OVER_NOISE_DB = 12f       // desktop SPEECH_GATE_OVER_NOISE_DB
            const val FLOOR_DB = -60f           // desktop WATCH_GATE_FLOOR_DB
            const val NOISE_S = 10f             // desktop NOISE_WINDOW_S
        }
    }

    /**
     * The chain for one take (kept across pause and resume). [process] works in place on 16-bit PCM;
     * any chunk length is fine. Not thread-safe: the capture thread only.
     */
    class Processor(val settings: Settings, val key: String = "builtin") {
        private val hp: Array<Biquad> = if (settings.highPassHz > 0) arrayOf(
            Biquad.highPass(settings.highPassHz.toFloat(), 0.5412f),   // 4th-order Butterworth Qs
            Biquad.highPass(settings.highPassHz.toFloat(), 1.3066f),
        ) else emptyArray()
        private val gate = Gate()
        private val speech = FloatArray((GAIN_WINDOW_S * 40).toInt())
        private var speechN = 0
        private var speechI = 0
        private var moving = false
        /** Auto gain now, in dB; the remembered gain for this mic to start. */
        var gainDb = if (settings.autoGain) (lastGain[key] ?: 0f).coerceIn(-MAX_CUT_DB, settings.maxGainDb.toFloat()) else 0f
            private set
        private var curLin = lin(gainDb)
        private var stepLin = 0f
        private var blockPeak = 0f
        private var blockLen = 0
        private val ceiling = lin(LIMIT_DB)
        private var env = 1f
        private val release = (1 - exp(-1.0 / (0.1 * RATE))).toFloat()

        fun process(buf: ShortArray, n: Int = buf.size) {
            for (k in 0 until n) {
                var x = buf[k] / 32768f
                for (f in hp) x = f.run(x)
                blockPeak = maxOf(blockPeak, abs(x))
                if (++blockLen == BLOCK) endBlock()
                var y = x * curLin
                curLin += stepLin
                if (settings.limiter) {
                    val a = abs(y)
                    val need = if (a > ceiling) ceiling / a else 1f
                    env = if (need < env) need else env + (1f - env) * release
                    y *= env
                }
                buf[k] = (y * 32768f).toInt().coerceIn(-32768, 32767).toShort()
            }
        }

        private fun endBlock() {
            val p = db(blockPeak)
            blockPeak = 0f
            blockLen = 0
            val isSpeech = gate.speech(p)
            val from = gainDb
            if (settings.autoGain && isSpeech) {
                speech[speechI] = p
                speechI = (speechI + 1) % speech.size
                if (speechN < speech.size) speechN++
                if (speechN >= GAIN_MIN_SPEECH_S * 40) {
                    val sorted = speech.copyOf(speechN).also { it.sort() }
                    val level = sorted[((speechN - 1) * 95) / 100]
                    val want = (settings.targetDb - level).coerceIn(-MAX_CUT_DB, settings.maxGainDb.toFloat())
                    val err = want - gainDb
                    // Settle inside the deadband: start moving only when more than DEADBAND_DB off.
                    if (abs(err) > DEADBAND_DB || moving) {
                        moving = abs(err) > 0.5f
                        val rate = if (abs(err) > FAR_DB) SLEW_FAR_DB_S else SLEW_DB_S
                        val step = rate * BLOCK / RATE
                        gainDb += err.coerceIn(-step, step)
                        lastGain[key] = gainDb
                    }
                }
            }
            stepLin = if (gainDb != from) (lin(gainDb) - curLin) / BLOCK else 0f
            if (gainDb == from) curLin = lin(gainDb)
        }
    }

    /**
     * Too-quiet warning, the desktop's watch.py rule on the audio that goes to the model (after the
     * chain, so with auto gain on it only fires once the gain is at its ceiling, as the desktop's
     * does). Speech blocks are collected over [WINDOW_S] of *recording* time across takes; once that
     * much has been recorded and it holds [MIN_SPEECH_S] of speech, their 95th-percentile peak is
     * judged: [MARGIN_DB] or more under [TARGET_LO_DB] warns once, then nothing for [REPEAT_MS].
     * Switching mic starts the window again. One per process ([shared]), fed by every take.
     */
    class QuietWatch {
        private val speech = ArrayDeque<Pair<Float, Float>>()   // (recording clock s, peak dBFS)
        private val gate = Gate()
        private var clock = 0f
        private var key: String? = null
        private var quietUntil = 0L

        /** Feeds one 25 ms block's peak (dBFS) of mic [k]; returns the judged level when it warns, else null. */
        @Synchronized
        fun block(k: String, peakDb: Float, nowMs: Long): Float? {
            if (k != key) { key = k; reset() }
            clock += BLOCK / RATE.toFloat()
            if (gate.speech(peakDb)) speech.addLast(clock to peakDb)
            while (speech.isNotEmpty() && clock - speech.first().first > WINDOW_S) speech.removeFirst()
            if (clock < WINDOW_S || nowMs < quietUntil) return null
            if (speech.size * BLOCK / RATE.toFloat() < MIN_SPEECH_S) return null
            val sorted = speech.map { it.second }.sorted()
            val level = sorted[((sorted.size - 1) * 95) / 100]
            if (TARGET_LO_DB - level < MARGIN_DB) return null
            quietUntil = nowMs + REPEAT_MS
            reset()
            return level
        }

        @Synchronized
        fun reset() { speech.clear(); clock = 0f }

        companion object {
            const val WINDOW_S = 180f            // desktop quiet_window_min 3
            const val MIN_SPEECH_S = 20f         // desktop MIN_SPEECH_S
            const val MARGIN_DB = 6f             // desktop quiet_margin_db
            const val TARGET_LO_DB = -18f        // desktop TARGET_LO_DB
            const val REPEAT_MS = 30 * 60_000L   // desktop REPEAT_S
            val shared = QuietWatch()
        }
    }
}
