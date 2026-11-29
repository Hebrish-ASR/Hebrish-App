package app.hebrish.dictation

import app.hebrish.core.Recorder
import app.hebrish.core.Tape
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.PI
import kotlin.math.sin
import kotlin.random.Random
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Transcription Mode's file pieces (1.040): desktop split_points with FILE_PIECE_S = 60, forced at 75 s. */
class FilePiecesTest {
    private val rate = 16000

    /** Tone bursts every 0.25 s over a hiss: speech-like loudness with no pause of 0.6 s. */
    private fun talking(seconds: Float, r: Random = Random(1)): FloatArray {
        val x = FloatArray((rate * seconds).toInt()) { (r.nextFloat() * 2 - 1) * 0.002f }
        for (i in x.indices) if ((i / (rate / 4)) % 2 == 0) x[i] += 0.2f * sin(2 * PI * 200 * i / rate).toFloat()
        return x
    }

    private fun hush(x: FloatArray, from: Float, to: Float, r: Random = Random(2)) {
        for (i in (from * rate).toInt() until (to * rate).toInt()) x[i] = (r.nextFloat() * 2 - 1) * 0.002f
    }

    @Test fun underAMinuteIsNotCut() = assertNull(Recorder.FilePieces.cut(talking(59f)))

    @Test fun noPauseAtSixtyReadsOn() = assertNull(Recorder.FilePieces.cut(talking(60f)))

    @Test fun cutsInTheMiddleOfAPause() {
        val x = talking(62f)
        hush(x, 57.5f, 58.5f)                                   // quiet from 57.25 (a gap) to 58.5
        val at = Recorder.FilePieces.cut(x, 60 * rate)
        assertNotNull(at)
        assertTrue("cut at ${at!! / rate.toFloat()} s", at in (57.5f * rate).toInt()..(58.3f * rate).toInt())
    }

    @Test fun forcedAtSeventyFive() {
        val x = talking(75f)
        assertNull(Recorder.FilePieces.cut(x, (74.5f * rate).toInt()))
        val at = Recorder.FilePieces.cut(x)
        assertNotNull(at)
        assertTrue(at!! in 69 * rate until 75 * rate)
    }

    @Test fun aPauseBeforeAMinuteIsNotUsed() {
        val x = talking(70f)
        hush(x, 30f, 32f)                                       // outside the last 6 s of the window
        assertNull(Recorder.FilePieces.cut(x, 60 * rate))
    }

    @Test fun fileIsCutIntoMinutePieces() {
        val x = talking(250f)
        for (s in 20..240 step 20) hush(x, s - 0.5f, s + 0.5f)
        val f = File.createTempFile("recording-test", ".wav")
        try {
            val pcm = ByteBuffer.allocate(x.size * 2).order(ByteOrder.LITTLE_ENDIAN)
            for (v in x) pcm.putShort((v * 32767).toInt().toShort())
            f.writeBytes(Tape.header(x.size * 2) + pcm.array())
            val pieces = ArrayList<Int>()
            val rest = Tape.segments(f, { false }) { pieces.add(it.size) }
            assertTrue("pieces $pieces", pieces.size >= 2)
            for (n in pieces) assertTrue("piece of ${n / rate.toFloat()} s", n >= 54 * rate && n <= 75 * rate)
            assertTrue(rest.size <= 75 * rate)
            assertEquals(x.size, pieces.sum() + rest.size)
        } finally {
            f.delete()
        }
    }
}
