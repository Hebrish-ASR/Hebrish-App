package app.hebrish.dictation

import app.hebrish.core.MicChain
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.sin

/** Mic tuning (2026-12-02): the in-app chain and the too-quiet rule, on synthetic audio only. */
class MicChainTest {
    private val rate = MicChain.RATE

    @Before fun clean() = MicChain.forgetGains()

    private fun sine(hz: Double, amp: Double, seconds: Double, from: Int = 0) =
        ShortArray((seconds * rate).toInt()) { (amp * 32767 * sin(2 * PI * hz * (it + from) / rate)).toInt().toShort() }

    /** "Speech": 0.5 s of 1 kHz at [amp], then 0.5 s of faint hiss, repeated. */
    private fun bursts(amp: Double, seconds: Int): ShortArray {
        val r = java.util.Random(1)
        return ShortArray(seconds * rate) {
            if ((it / (rate / 2)) % 2 == 0) (amp * 32767 * sin(2 * PI * 1000.0 * it / rate)).toInt().toShort()
            else ((r.nextDouble() - 0.5) * amp * 32767 / 50).toInt().toShort()
        }
    }

    private fun peakDb(x: ShortArray, from: Int, to: Int): Float {
        var p = 0
        for (i in from until to) p = maxOf(p, abs(x[i].toInt()))
        return MicChain.db(p / 32768f)
    }

    private fun run(s: MicChain.Settings, x: ShortArray): ShortArray {
        val p = MicChain.Processor(s)
        // Odd chunk sizes, as AudioRecord.read may return.
        var i = 0
        while (i < x.size) {
            val n = minOf(1234, x.size - i)
            val c = x.copyOfRange(i, i + n)
            p.process(c, n)
            c.copyInto(x, i)
            i += n
        }
        return x
    }

    private val filterOnly = MicChain.Settings(autoGain = false, limiter = false)

    @Test fun highPassCutsRumble() {
        val y = run(filterOnly, sine(30.0, 0.5, 2.0))
        assertTrue(peakDb(y, rate, 2 * rate) < MicChain.db(0.5f) - 30)
    }

    @Test fun highPassKeepsVoice() {
        val y = run(filterOnly, sine(1000.0, 0.5, 2.0))
        assertEquals(MicChain.db(0.5f), peakDb(y, rate, 2 * rate), 0.5f)
    }

    @Test fun autoGainBringsQuietSpeechToTarget() {
        val y = run(MicChain.Settings(), bursts(0.03, 30))   // speech peaks about -30 dBFS
        val last = peakDb(y, 29 * rate - rate / 2 - rate / 2, 29 * rate - rate / 2)
        assertEquals(-10f, last, 3.5f)
    }

    @Test fun autoGainStopsAtItsCeiling() {
        val y = run(MicChain.Settings(maxGainDb = 12), bursts(0.003, 30))   // about -50 dBFS: needs 40 dB
        val last = peakDb(y, 28 * rate, 28 * rate + rate / 2)
        assertEquals(MicChain.db(0.003f) + 12, last, 1f)
    }

    @Test fun autoGainHoldsInSilence() {
        val p = MicChain.Processor(MicChain.Settings())
        p.process(bursts(0.03, 20))
        val g = p.gainDb
        p.process(ShortArray(10 * rate))
        assertEquals(g, p.gainDb, 0.001f)
    }

    @Test fun limiterHoldsTheCeiling() {
        val y = run(MicChain.Settings(highPassHz = 0, autoGain = false), sine(1000.0, 1.0, 1.0))
        assertTrue(peakDb(y, 0, y.size) <= MicChain.LIMIT_DB + 0.1f)
    }

    @Test fun offPassesThroughUntouchedWhenEveryStageIsOff() {
        val x = sine(440.0, 0.2, 0.5)
        val y = run(MicChain.Settings(highPassHz = 0, autoGain = false, limiter = false), x.copyOf())
        for (i in x.indices) assertTrue(abs(x[i] - y[i]) <= 1)
    }

    /** Three minutes of recording, speech blocks at [speechDb] half the time; returns how many warnings came. */
    private fun watch(w: MicChain.QuietWatch, speechDb: Float, blocks: Int = 7300, now: Long = 0L): Int {
        var warned = 0
        for (b in 0 until blocks) if (w.block("builtin", if ((b / 20) % 2 == 0) speechDb else -80f, now) != null) warned++
        return warned
    }

    @Test fun quietSpeechWarnsOnce() {
        val w = MicChain.QuietWatch()
        assertEquals(1, watch(w, -40f))
        assertEquals(0, watch(w, -40f, now = 60_000L))          // inside the 30 min repeat
    }

    @Test fun speechInTheBandDoesNotWarn() = assertEquals(0, watch(MicChain.QuietWatch(), -14f))

    @Test fun justInsideTheMarginDoesNotWarn() = assertEquals(0, watch(MicChain.QuietWatch(), -23f))   // 5 dB under -18

    @Test fun beforeTheWindowNothingIsJudged() {
        val w = MicChain.QuietWatch()
        assertEquals(0, watch(w, -40f, blocks = 7000))            // 175 s of recording
        assertNull(w.block("builtin", -40f, 0L))
    }

    @Test fun anotherMicStartsAgain() {
        val w = MicChain.QuietWatch()
        watch(w, -40f, blocks = 7000)
        assertNull(w.block("8:Some USB mic", -40f, 0L))
        assertEquals(0, watch(w, -40f, blocks = 100))             // the builtin window was thrown away by the switch
    }
}
