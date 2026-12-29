"""The "send the bot" card shown for an empty inline query."""
from config import settings
from handlers import inline


def test_share_card_carries_senders_invite_link(monkeypatch):
    monkeypatch.setattr(settings, "bot_username", "yuklayordamchi_bot")
    for lang in ("uz", "ru", "en"):
        card = inline._share_card(lang, 12345)
        assert card.id == "share"
        assert card.title and card.title.startswith("📨")
        assert card.description
        button = card.reply_markup.inline_keyboard[0][0]
        assert button.url == "https://t.me/yuklayordamchi_bot?start=ref_12345"
        text = card.input_message_content.message_text
        assert "@yuklayordamchi_bot" in text and "{bot}" not in text
        assert card.input_message_content.parse_mode == "HTML"


def test_share_card_without_user_links_to_bot(monkeypatch):
    monkeypatch.setattr(settings, "bot_username", "@yuklayordamchi_bot")
    card = inline._share_card("uz", None)
    assert card.reply_markup.inline_keyboard[0][0].url == "https://t.me/yuklayordamchi_bot"
