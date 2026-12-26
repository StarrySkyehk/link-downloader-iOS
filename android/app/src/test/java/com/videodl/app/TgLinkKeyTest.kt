package com.videodl.app

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Test

class TgLinkKeyTest {
    private fun waiting(url: String) = TgModel.linkKey(JSONObject().put("url", url))

    @Test fun sameCardBeforeAndAfterEngineStartup() {
        val publicPost = JSONObject().put("username", "Example").put("post", 45)
        assertEquals(TgModel.linkKey(publicPost), waiting("https://t.me/Example/45"))
        assertEquals(TgModel.linkKey(publicPost), waiting("https://telegram.me/s/example/45?single"))
        assertEquals(TgModel.linkKey(publicPost), waiting("t.me/example?post=45"))
        val privatePost = JSONObject().put("channel", 12345678901L).put("post", 12)
        assertEquals(TgModel.linkKey(privatePost), waiting("https://t.me/c/12345678901/7/12"))
        val invite = JSONObject().put("invite", "Code_abC")
        assertEquals(TgModel.linkKey(invite), waiting("https://t.me/+Code_abC"))
        assertEquals(TgModel.linkKey(invite), waiting("https://t.me/joinchat/Code_abC"))
        assertEquals(TgModel.linkKey(JSONObject().put("saved", true)), waiting("tg://saved"))
    }

    @Test fun keepDifferentMessagesAndInvitesSeparate() {
        assertNotEquals(waiting("t.me/example"), waiting("t.me/example/10"))
        assertNotEquals(waiting("t.me/example/10"), waiting("t.me/example/11"))
        assertNotEquals(waiting("t.me/c/456/7/1"), waiting("t.me/c/456/7/2"))
        assertNotEquals(waiting("t.me/c/456/10"), waiting("t.me/c/457/10"))
        assertNotEquals(waiting("t.me/+Code_abC"), waiting("t.me/+CODE_ABC"))
    }

    @Test fun privateChatsRequireExplicitSelectionAndNeverBecomeLinks() {
        val chat = JSONObject().put("kind", "private").put("token", "first").put("title", "示例")
        val rows = JSONArray().put(chat).put(JSONObject().put("kind", "private").put("token", "second"))
            .put(JSONObject().put("kind", "channel").put("url", "https://t.me/example"))
            .put(JSONObject().put("kind", "private").put("url", "https://t.me/fake"))
        val normal = TgPicker()
        normal.load(rows)
        assertEquals(1, normal.dialogs?.size)
        normal.checked.addAll(listOf("first", "https://t.me/example"))
        assertEquals("example", normal.selected().single().getString("username"))
        val personal = TgPicker(true)
        personal.load(rows)
        assertEquals(2, personal.dialogs?.size)
        personal.checked.addAll(listOf("first", "second", "https://t.me/example", "other"))
        val links = personal.selected()
        assertEquals(2, links.size)
        assertNotEquals(TgModel.linkKey(links[0]), TgModel.linkKey(links[1]))
        assertEquals(false, TgModel.isTgUrl(TgModel.linkKey(links[0])))
        val s = TgShare(1, links[0], 1)
        s.res = chat
        s.title = chat.getString("title")
        assertEquals("", s.url)
        assertEquals("私聊", s.folder)
        val photo = TgItem(JSONObject().put("id", "1").put("kind", "photo").put("name", "Telegram [1].jpg").put("title", "正文"))
        s.items["photo"] = androidx.compose.runtime.mutableStateListOf(photo)
        s.selectKind("video")
        s.filter = "视频筛选词"
        s.selectKind("photo")
        assertEquals("", s.filter)
        assertEquals(listOf(photo), s.visible())
        assertEquals("", s.messageUrl(photo))
        assertEquals("Telegram [1].jpg", s.downloadTitle(listOf(photo)))
        assertEquals("图片", TG_KIND_NAMES["photo"])
        assertEquals("动图", TG_KIND_NAMES["gif"])
        assertEquals(true, TG_KINDS.containsAll(listOf("photo", "gif")))
    }
}
