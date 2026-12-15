package app.hebrish.core

import android.content.Context
import android.os.SystemClock
import java.util.concurrent.Executors

/**
 * Decodes one take while it is still being recorded. Pair it with a [Recorder] whose
 * `onSegment` calls [add]: every segment the recorder cuts at a pause is decoded at once on a
 * single worker thread, in order. When the user stops, [finish] decodes only the audio since the
 * last cut, so the wait after Stop is the tail of the take, not all of it.
 *
 * With [onText] set, each segment's text is handed over as soon as it is decoded ("type as you
 * go"), and [finish] returns only what has not been handed over yet. Without it, [finish] returns
 * the whole take. Callbacks run on the worker thread. Text goes through the disfluency chop
 * ([Disfluency], always on), then the personal dictionary
 * ([PersonalDictionary]), read once per take, and [OutputStyle] ([allCaps]: the setting as it was
 * when the take started, unless the caller changes it for this take).
 *
 * Seams (0.8.2, the desktop 0.7.6 fix; docs/maintaining.md, "Context at the seams"): each segment
 * after the first is decoded after the last [CONTEXT_SECONDS] of the one before it
 * ([Transcriber.transcribeAfter]), so Parakeet hears the sentence go on instead of treating every
 * segment as a whole utterance ("word. Capital", "word Capital"). A segment's closing "." is held
 * back until the next segment shows whether the sentence really ended ([afterHeldStop]). A piece
 * of text handed over can therefore start with ". " (the held stop, glued to the text before it):
 * callers put no separating space before text that starts with a mark ([join]).
 *
 * [language] (2026-11-16, docs/maintaining.md "Hebrew model switching"): a language model (the
 * Hebrew line), decided by the caller at the start of the take. Its pieces go through
 * [StreamingTranscriber] whole, with none of the English-only steps: no seam context or held full
 * stop (the model writes no punctuation or case), no disfluency chop (English fillers), no
 * personal dictionary (Latin-letter spellings) and no ALL CAPS. [dropFinalStop] still applies.
 *
 * Streaming (B-13, 2026-11-17; docs/maintaining.md "Shakshuka streaming"): when the selected model
 * streams ([Catalogue.Model.streaming], Shakshuka) and this is not a language take, the whole take is
 * one [OnlineSlot.Live] stream: each segment [add]ed is fed into it (no seams, so no seam context
 * or held full stop), and with [onText] set, [follow] also feeds the recorder's open segment every
 * [FOLLOW_MS], so words are handed over while the user speaks. [StreamRelease] decides how much
 * goes out at a time (whole words, a phrase at a time, as on desktop); each released piece gets
 * the disfluency chop, the personal dictionary and ALL CAPS. [finish] feeds what is left, pads,
 * ends the stream and hands over the rest. The noise filter does not apply (as on desktop).
 */
class TakeDecoder(ctx: Context, val language: Catalogue.Model? = null, private val onText: ((String) -> Unit)? = null) {
    /** The signature before 2026-11-16 (onText second), for callers outside this app that link android/core. */
    constructor(ctx: Context, onText: ((String) -> Unit)?) : this(ctx, null, onText)

    private val app = ctx.applicationContext
    private val worker = Executors.newSingleThreadExecutor()
    /** The selected model when it streams (Shakshuka) and this is not a language take; read once per take. */
    private val streamModel: Catalogue.Model? = if (language == null) runCatching { Transcriber.streamingModel(app) }.getOrNull() else null
    /** This take goes through one live stream (see the class doc). */
    val streaming: Boolean get() = streamModel != null
    private val held = StringBuilder()
    private val hebrew = language?.language != null
    /**
     * This take in ALL CAPS. Starts as the setting; the keyboard's A chip changes it for one take
     * (B-113). Applied when text is handed over, not when it is decoded, so a change while recording
     * counts for everything not handed over yet: without [onText], the whole take.
     */
    @Volatile var allCaps = !hebrew && OutputStyle.allCaps(app)
    private val noiseFilter = VoiceDetection.level(app)
    /**
     * The personal dictionary (0.9.0, [PersonalDictionary]), read on the worker at the take's
     * first piece and kept for the whole take. Applied before ALL CAPS, after the seam rules.
     */
    private val dictionary by lazy { runCatching { PersonalDictionary.compile(PersonalDictionary.entries(app)) }.getOrDefault { it } }
    @Volatile private var cancelled = false
    /** True once [cancel] ran: a piece already posted to the UI thread before it must not go in. */
    val isCancelled: Boolean get() = cancelled
    @Volatile private var failure: Throwable? = null
    @Volatile var segmentsDecoded = 0
        private set
    /** Segments handed to [add] so far; a take with any is never "too short". */
    @Volatile var segmentsQueued = 0
        private set

    /**
     * B-105, "No full stop at the end": [finish] drops the take's final full stop
     * ([withoutFinalStop]) from the last piece before it is kept or handed over, so what is typed,
     * [text] (History) and the caller's last transcript all lack it, as with ALL CAPS and the
     * personal dictionary. Read when [finish] runs, so callers set it just before (a quick toggle
     * during the take counts). Off by default; the other screens never set it.
     */
    @Volatile var dropFinalStop = false

    /**
     * What one take cost (0.8.1, for the history export: "see how the Android inference is
     * doing", Daniel 2026-10-23). Times are wall clock on the worker thread. [decodeSeconds] is
     * the sum of every decode call (trim + pad + sherpa-onnx decode, context included) and excludes
     * [loadSeconds], the model load a take paid when the model was not in memory yet.
     * [waitSeconds] is Stop to text: what the user actually waited. [contextSeconds] (0.8.2) is the
     * audio decoded a second time as context at the seams, before trimming.
     */
    data class Stats(
        val audioSeconds: Double,
        val decodeSeconds: Double,
        val loadSeconds: Double,
        val waitSeconds: Double,
        val segments: Int,
        val allCaps: Boolean,
        val typeAsYouGo: Boolean,
        val contextSeconds: Double = 0.0,
        /** The model that decoded the take when it wasn't the selected one (a language model); null = selected. */
        val model: Catalogue.Model? = null,
        /** "he" for a take decoded by the Hebrew model, "en" otherwise (2026-11-16). */
        val language: String = "en",
        /** The selected model streamed the take (Shakshuka, B-13). */
        val streaming: Boolean = false,
    )

    /** The take so far in normal case: what the seam and repeat rules look back at. */
    private val all = StringBuilder()
    /** The take as handed over ([allCaps] applied): [text]. */
    private val out = StringBuilder()
    @Volatile private var audioSamples = 0L
    @Volatile private var decodeMs = 0L
    @Volatile private var loadMs = 0L
    @Volatile private var waitMs = 0L
    @Volatile private var contextSamples = 0L

    // Seam state, worker thread only.
    /** The end of the previous segment, when it was cut in a pause; null otherwise. */
    private var context: FloatArray? = null
    /** Speech level of the last piece that gave text, for [VoiceDetection.faint]; 0 until there is one. */
    private var takeLevel = 0f
    /** The previous piece's closing "." was held back. */
    private var stopHeld = false

    // Streaming state, worker thread only. Positions are samples from the start of the take.
    private var live: OnlineSlot.Live? = null
    private val release = StreamRelease()
    /** Where the open segment starts (the sum of the segments [add]ed so far). */
    private var base = 0L
    /** How far the stream has been fed: past [base] when [follow] fed part of a segment before its cut. */
    private var fedTo = 0L
    /** Segments [add]ed so far; [follow] only feeds an open segment with this many cuts before it. */
    private var cutsAdded = 0
    @Volatile private var follower: java.util.concurrent.ScheduledExecutorService? = null
    private val polling = java.util.concurrent.atomic.AtomicBoolean(false)

    /** The whole take's text, including parts already handed to [onText]. Valid once [finish] is done. */
    val text: String get() = synchronized(all) { out.toString() }

    /** Valid once [finish] has called back. */
    fun stats() = Stats(audioSamples / Transcriber.SAMPLE_RATE.toDouble(), decodeMs / 1000.0, loadMs / 1000.0,
        waitMs / 1000.0, segmentsDecoded, allCaps, onText != null, contextSamples / Transcriber.SAMPLE_RATE.toDouble(),
        language, language?.language ?: "en", streamModel != null)

    /** Worker thread only: loads the model if needed (timed apart), then decodes (timed). */
    private fun <T> timed(decode: () -> T): T {
        if (language != null && !StreamingTranscriber.isLoaded(app, language)) {
            val t = SystemClock.elapsedRealtime()
            StreamingTranscriber.load(app, language)
            loadMs += SystemClock.elapsedRealtime() - t
        } else if (streamModel != null && !StreamingTranscriber.dictation.isLoaded(app, streamModel)) {
            val t = SystemClock.elapsedRealtime()
            StreamingTranscriber.dictation.load(app, streamModel)
            loadMs += SystemClock.elapsedRealtime() - t
        } else if (language == null && streamModel == null && !Transcriber.isLoaded(app)) {
            val t = SystemClock.elapsedRealtime()
            Transcriber.load(app)
            loadMs += SystemClock.elapsedRealtime() - t
        }
        val t = SystemClock.elapsedRealtime()
        return decode().also { decodeMs += SystemClock.elapsedRealtime() - t }
    }

    /** Worker thread only. Room noise, or breath and murmur after speech: decoding could only invent words. */
    private fun background(samples: FloatArray) =
        VoiceDetection.noiseOnly(samples, noiseFilter) ||
            (noiseFilter > 0 && VoiceDetection.faint(samples, if (takeLevel > 0f) takeLevel else usual))

    /** The usual speech level (1.038), read once per take; used until the take gives text. */
    private val usual by lazy { VoiceDetection.usualLevel(app) }

    private fun heard(samples: FloatArray, text: String) {
        if (text.isNotBlank()) {
            takeLevel = VoiceDetection.speechLevel(samples)
            if (language == null) VoiceDetection.learnLevel(app, samples)
        }
    }

    /**
     * Worker thread only. Decodes one piece (with the previous segment's end as context when there
     * is usable context) and returns what to hand over, seam applied, in normal case; "" for nothing.
     */
    private fun piece(samples: FloatArray, last: Boolean): String {
        if (language != null) {
            if (background(samples)) return ""
            return timed { StreamingTranscriber.transcribe(app, language, samples) }.also { heard(samples, it) }
        }
        val ctx = context?.takeIf { it.size >= Transcriber.SAMPLE_RATE * MIN_CONTEXT_SECONDS && Transcriber.hasSpeech(it) }
        val (decoded, stop) = if (background(samples)) {
            "" to null                                  // background only: decoding could only invent words
        } else if (ctx != null) {
            contextSamples += ctx.size
            timed { Transcriber.transcribeAfter(app, samples, ctx) }
        } else timed { Transcriber.transcribe(app, samples) } to null
        heard(samples, decoded)
        // Context for the next piece only after a cut in a pause: a hard cut (28 s without one)
        // can land inside a word, which would then straddle the boundary.
        context = if (!last && (Transcriber.trailingQuietSeconds(samples) ?: 0f) >= PAUSE_CUT_SECONDS)
            samples.copyOfRange((samples.size - Transcriber.SAMPLE_RATE * CONTEXT_SECONDS).coerceAtLeast(0), samples.size)
        else null
        // 1.001: fillers out first, 1.007 repeats too (../shared/disfluencies.md); the take so far
        // (its held full stop back on) catches a repeat across the seam
        val before = synchronized(all) { all.toString() } + if (stopHeld) "." else ""
        var text = Disfluency.chop(decoded, before)
        var lead = ""
        if (text.isNotEmpty() && stopHeld) {
            val seam = afterHeldStop(text, stop)
            text = seam.trimStart('.', ' ')
            lead = if (seam.startsWith(".")) ". " else ""
            stopHeld = false
        } else if (stopHeld && last) {
            stopHeld = false
            return "."
        }
        if (text.isEmpty()) return lead.trimEnd()
        if (!last && holdStop(text)) {
            text = text.dropLast(1)
            stopHeld = true
        }
        return lead + dictionary(text)
    }

    /**
     * Worker thread only, streaming takes. Feeds [chunk] (audio that starts at take position [start])
     * past what the stream already has, and returns the newly released text, in normal case; "" for nothing.
     */
    private fun streamPiece(chunk: FloatArray, start: Long, last: Boolean): String {
        val model = streamModel ?: return ""
        val from = (fedTo - start).coerceIn(0L, chunk.size.toLong()).toInt()
        val result = timed {
            val s = live ?: StreamingTranscriber.dictation.open(app, model).also { live = it }
            s.accept(if (from == 0) chunk else chunk.copyOfRange(from, chunk.size), last)
        }
        fedTo = maxOf(fedTo, start + chunk.size)
        if (last) live?.close()
        val raw = release.next(result, last, SystemClock.elapsedRealtime()).trim()
        if (raw.isEmpty()) return ""
        val text = Disfluency.chop(raw, synchronized(all) { all.toString() })
        return if (text.isEmpty()) "" else dictionary(text)
    }

    /** Worker thread only, streaming takes: a segment the recorder cut. */
    private fun streamSegment(samples: FloatArray): String {
        val start = base
        base += samples.size
        cutsAdded++
        return streamPiece(samples, start, last = false)
    }

    /**
     * Streaming takes with [onText] only (else a no-op): every [FOLLOW_MS] feeds [recorder]'s open
     * segment (the audio not cut yet) into the stream on the worker, so words are handed over while
     * the user speaks instead of at the next pause cut. One poll at a time; stops at [finish] or
     * [cancel]. Call once, after creating the recorder whose `onSegment` calls [add].
     */
    fun follow(recorder: Recorder) {
        if (streamModel == null || onText == null || follower != null || cancelled) return
        val timer = Executors.newSingleThreadScheduledExecutor { r -> Thread(r, "stream-follow").apply { isDaemon = true } }
        follower = timer
        timer.scheduleWithFixedDelay({
            if (!cancelled && polling.compareAndSet(false, true)) {
                try {
                    worker.execute { try { poll(recorder) } finally { polling.set(false) } }
                } catch (_: java.util.concurrent.RejectedExecutionException) {
                    polling.set(false)        // finish or cancel shut the worker down
                }
            }
        }, FOLLOW_MS, FOLLOW_MS, java.util.concurrent.TimeUnit.MILLISECONDS)
    }

    /** Worker thread. A cut not [add]ed yet (open.cut ahead of us) waits for its [add], queued right behind. */
    private fun poll(recorder: Recorder) {
        if (cancelled || failure != null) return
        val open = recorder.openSegment()
        if (open.cut != cutsAdded || base + open.samples.size <= fedTo) return
        runCatching { streamPiece(open.samples, base, last = false) }
            .onSuccess { text ->
                if (text.isEmpty() || cancelled) return@onSuccess
                handOver(text)
            }
            .onFailure { failure = it }
    }

    private fun keep(text: String) = synchronized(all) { all.append(join(all, text)) }

    /** Worker thread only: keeps [text] and, with [onText], hands it over in the take's style; else it waits for [finish]. */
    private fun handOver(text: String) {
        keep(text)
        if (onText == null) { held.append(join(held, text)); return }
        val styled = OutputStyle.apply(text, allCaps)
        synchronized(all) { out.append(join(out, styled)) }
        onText.invoke(styled)
    }

    /** Queues one recorded segment. Called from the recorder's capture thread. */
    fun add(samples: FloatArray) {
        if (cancelled) return
        segmentsQueued++
        audioSamples += samples.size
        // runCatching: a cancel racing this call has already shut the worker down.
        runCatching { worker.execute {
            if (cancelled || failure != null) return@execute
            runCatching { if (streamModel != null) streamSegment(samples) else piece(samples, last = false) }
                .onSuccess { text ->
                    segmentsDecoded++
                    if (text.isEmpty() || cancelled) return@onSuccess
                    handOver(text)
                }
                .onFailure { failure = it }
        } }
    }

    /**
     * Decodes [tail] after every queued segment, then calls [done] with the text not yet handed
     * to [onText]. A tail under [minTail] samples is skipped (a tap on Stop right after a cut),
     * though a held full stop is still put back.
     */
    fun finish(tail: FloatArray, minTail: Int = Transcriber.SAMPLE_RATE / 4, done: (Result<String>) -> Unit) {
        val stopped = SystemClock.elapsedRealtime()
        audioSamples += tail.size
        follower?.shutdownNow()
        worker.execute {
            val result = runCatching {
                failure?.let { throw it }
                val tailText = if (streamModel != null) streamPiece(tail, base, last = true)
                    else if (tail.size >= minTail) piece(tail, last = true)
                    else if (stopHeld) { stopHeld = false; "." } else ""
                // Only the last piece can end in "." (every earlier one held its stop back).
                val last = if (dropFinalStop) withoutFinalStop(tailText) else tailText
                if (last.isNotEmpty()) keep(last)
                val rest = OutputStyle.apply(held.toString() + join(held, last), allCaps)
                if (rest.isNotEmpty()) synchronized(all) { out.append(join(out, rest)) }
                rest
            }
            waitMs = SystemClock.elapsedRealtime() - stopped
            if (!cancelled) done(result)
        }
        worker.shutdown()
    }

    /** Drops the take: queued segments are skipped and no callback fires. */
    fun cancel() {
        cancelled = true
        follower?.shutdownNow()
        worker.shutdownNow()
    }

    companion object {
        /** Audio of the previous segment decoded again as context (desktop engine.CONTEXT_S). */
        const val CONTEXT_SECONDS = 3
        /** Streaming takes: how often [follow] feeds the open segment (desktop `_live_tick`, 500 ms). */
        const val FOLLOW_MS = 500L
        /** Less context than this is no context (desktop MIN_TAKE_S). */
        const val MIN_CONTEXT_SECONDS = 0.3f
        /**
         * Quiet at a segment's end that marks a cut in a pause. Recorder cuts after 0.6 s below
         * its own threshold; trim's threshold differs, so this is set a little lower.
         */
        const val PAUSE_CUT_SECONDS = 0.4f

        /** Function words that continue a sentence (desktop engine.CONTINUES). */
        val CONTINUES = """and or but so because since which who whom whose that than then to of for
            with without in on at by from as if when while where whether after before until till unless
            about into onto like plus nor yet although though""".split(Regex("\\s+")).filter { it.isNotEmpty() }.toSet()

        /** Hold back a piece's closing full stop while more may follow (desktop engine.hold_stop). */
        fun holdStop(text: String) = text.endsWith(".") && !text.endsWith("..")

        /**
         * What follows a held-back full stop (desktop engine.after_held_stop): ". " + the text with a
         * capital when the model, hearing the end of the previous piece with this one, ended that
         * piece with a sentence mark; " " + the text in the model's case when it did not. [stop] null
         * (no usable context): lower-case first word or a word in [CONTINUES] continues the
         * sentence, anything else starts a new one.
         */
        fun afterHeldStop(text: String, stop: Boolean?): String {
            if (stop != null) return if (stop) ". " + text.take(1).uppercase() + text.drop(1) else " $text"
            val first = text.substringBefore(' ')
            if (first.take(1).let { it.isNotEmpty() && it[0].isLowerCase() }) return " $text"
            if (first.lowercase().trim(',', ';', ':') in CONTINUES && !(first.length > 1 && first[1].isUpperCase()))
                return " " + text.take(1).lowercase() + text.drop(1)
            return ". $text"
        }

        /**
         * [text] without its final full stop (B-105): only a single "." at the very end goes, after
         * trailing whitespace; "..." (an ellipsis), "?" and "!" stay, and so does every full stop
         * inside the text. An abbreviation at the end loses its dot too ("e.g." becomes "e.g").
         */
        fun withoutFinalStop(text: String): String {
            val t = text.trimEnd()
            return if (t.endsWith(".") && !t.endsWith("..")) t.dropLast(1).trimEnd() else text
        }

        /**
         * [text] as it goes after [before]: a space between them, unless [before] is empty or ends
         * in whitespace, or [text] starts with a mark that attaches to the word before it (a held
         * full stop handed over as ". Next").
         */
        fun join(before: CharSequence, text: String): String =
            if (before.isEmpty() || before.last().isWhitespace() || text.isEmpty() || text[0] in ".,;:?!") text else " $text"
    }
}
