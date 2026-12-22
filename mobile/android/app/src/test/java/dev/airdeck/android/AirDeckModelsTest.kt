package dev.airdeck.android

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class AirDeckModelsTest {
    @Test
    fun parsesTailscaleHttpsAndLanPairUrls() {
        val ts = AirDeckConfig.parsePairUrl("https://airdeck-mac.tail1234.ts.net/pair?token=abc_123")
        assertEquals("https://airdeck-mac.tail1234.ts.net", ts?.baseUrl)
        assertEquals("abc_123", ts?.token)
        assertEquals("wss://airdeck-mac.tail1234.ts.net/ws?token=abc_123", ts?.webSocketUrl())

        val lan = AirDeckConfig.parsePairUrl("http://192.168.1.25:8767/pair?token=xyz999")
        assertEquals("http://192.168.1.25:8767", lan?.baseUrl)
        assertEquals("ws://192.168.1.25:8767/ws?token=xyz999", lan?.webSocketUrl())

        assertNull(AirDeckConfig.parsePairUrl("https://airdeck-mac.ts.net/pair"))
        assertNull(AirDeckConfig.parsePairUrl("not-a-url"))
    }

    @Test
    fun escapesFreefallTypeQuotesAndBackslashes() {
        assertEquals("""hello \"world\" \\ path""", escapeFreefallType("""hello "world" \ path"""))
    }
}
