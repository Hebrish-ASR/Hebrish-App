package app.hebrish.dictation

import app.hebrish.core.Transcriber
import org.junit.Assert.assertEquals
import org.junit.Test

/** Twin of desktop `test_space_before_a_currency_sign`. */
class CurrencySpaceTest {
    @Test fun spaceBeforeCurrency() {
        assertEquals("so let's say \$400 it does", Transcriber.modelText("so let's say\$400 it does"))
        assertEquals("for like \$100, \$150.", Transcriber.modelText("for like\$100,\$150."))
        for (same in listOf("\$5 is", "up to \$200", "US\$5 and CA\$812", "(\$40)", "\$30-\$40", "costs 10\$"))
            assertEquals(same, Transcriber.modelText(same))
    }
}
