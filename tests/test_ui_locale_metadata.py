import ast
from pathlib import Path
from types import SimpleNamespace

from bot.cogs.achievement.views import RankView
from bot.cogs.privateroom.modals import PurchaseModal
from bot.utils import achievement_visibility, config, paths, t


ACHIEVEMENT_RANK_TEXT = {
    "achievements.rank.all_button_label": "🟣 All rankings",
    "achievements.rank.type_button_labels.reaction": "🔴 Reactions",
    "achievements.rank.type_button_labels.message": "🟡 Messages",
    "achievements.rank.type_button_labels.time_spent": "🔵 Voice",
    "achievements.rank.type_button_labels.checkin_sum": "🟠 Checkins",
    "achievements.rank.type_button_labels.checkin_combo": "🟢 Streaks",
}
PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_local_copy_overrides_only_compatible_fields_and_preserves_deployed_content(tmp_path, monkeypatch):
    base = tmp_path / "bot" / "locales" / "zh_CN"
    local = tmp_path / "local" / "locales" / "zh_CN"
    for folder in (base, local):
        folder.mkdir(parents=True)
    monkeypatch.setattr(paths, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(config, "_locales_dir", lambda: base.parent)
    monkeypatch.setattr(config, "_locales", {})
    monkeypatch.setattr(config, "_configs", {"main": {"locale": "zh_CN"}})
    original = "panel:\n  title: 'Hi {name}'\n  amount: 'Paid {cost}'\n  footer: Original\n"
    (base / "shop.yaml").write_text(original, encoding="utf-8")
    (local / "shop.yaml").write_text("panel:\n  title: 'Welcome {name}'\n  amount: 'Paid {price}'\n", encoding="utf-8")
    assert t("shop.panel.title", name="Alex") == "Welcome Alex"
    assert t("shop.panel.amount", cost=20) == "Paid 20"
    assert t("shop.panel.footer", lang="en_US") == "Original"
    assert (base / "shop.yaml").read_text(encoding="utf-8") == original

    custom = tmp_path / "local" / "images" / "checkin.png"
    custom.parent.mkdir()
    custom.touch()
    assert paths.image_path("checkin.png") == custom
    assert paths.image_path("other.png") == tmp_path / "resources" / "images" / "other.png"


PRIVATEROOM_TEXT = {
    "privateroom.messages.modal_title": "Purchase confirm",
    "privateroom.messages.modal_label": "Type yes",
    "privateroom.messages.modal_placeholder": "yes",
    "privateroom.messages.renewal_modal_title": "Renew confirm",
    "privateroom.messages.renewal_modal_label": "Type renew",
    "privateroom.messages.renewal_modal_placeholder": "renew",
}


def _modal_label_text(modal, component):
    return next(
        child.text for child in modal.children
        if getattr(child, "component", None) is component
    )


def test_privateroom_purchase_modal_text_comes_from_locale(monkeypatch):
    monkeypatch.setattr(
        "bot.cogs.privateroom.modals.t",
        lambda key, **kwargs: PRIVATEROOM_TEXT[key],
    )
    cog = SimpleNamespace(conf={})

    purchase_modal = PurchaseModal(cog=cog, cost=100, balance=200)
    renewal_modal = PurchaseModal(cog=cog, cost=100, balance=200, is_renewal=True)

    assert purchase_modal.title == "Purchase confirm"
    assert _modal_label_text(purchase_modal, purchase_modal.confirmation) == "Type yes"
    assert purchase_modal.confirmation.placeholder == "yes"
    assert renewal_modal.title == "Renew confirm"
    assert _modal_label_text(renewal_modal, renewal_modal.confirmation) == "Type renew"
    assert renewal_modal.confirmation.placeholder == "renew"


def test_achievement_rank_buttons_come_from_locale(monkeypatch):
    monkeypatch.setattr(
        "bot.cogs.achievement.views.t",
        lambda key, **kwargs: ACHIEVEMENT_RANK_TEXT[key],
    )
    monkeypatch.setattr(
        "bot.cogs.achievement.rank_locale.t",
        lambda key, **kwargs: ACHIEVEMENT_RANK_TEXT[key],
    )
    monkeypatch.setattr(
        "bot.cogs.achievement.views.config.get_config",
        lambda name: {"achievements_ranking_emoji": [":first_place:"]},
    )

    achievement_cog = SimpleNamespace(
        get_visible_achievement_rankings=lambda: [{"type": "reaction"}],
        get_visible_achievement_type_names=lambda: {"reaction": "Reaction"},
    )
    bot = SimpleNamespace(get_cog=lambda name: achievement_cog)

    view = RankView(bot=bot, year=None, month=None, all_rankings={})

    assert view.all_button.label == "All rankings"
    assert str(view.all_button.emoji) == "🟣"
    assert view.type_buttons[0].label == "Reactions"
    assert str(view.type_buttons[0].emoji) == "🔴"


def test_modal_text_inputs_use_discord_27_label_wrappers():
    offenders = []
    for path in sorted((PROJECT_ROOT / "bot").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            is_text_input = (
                isinstance(func, ast.Attribute) and func.attr == "TextInput"
            ) or (
                isinstance(func, ast.Name) and func.id == "TextInput"
            )
            if is_text_input and any(keyword.arg == "label" for keyword in node.keywords):
                offenders.append(f"{path.relative_to(PROJECT_ROOT)}:{node.lineno}")

    assert offenders == []


def test_visible_rankings_with_shop_disabled(monkeypatch):
    monkeypatch.setattr(
        achievement_visibility.config,
        "is_feature_enabled",
        lambda feature_name, default=True: feature_name != "shop",
    )

    hidden_types = achievement_visibility.resolve_hidden_achievement_types()

    assert achievement_visibility.filter_visible_achievement_rankings(
        [
            {"type": "message", "name": "Messages"},
            {"type": "giveaway", "name": "Giveaways"},
            {"type": "checkin_sum", "name": "Checkins"},
            {"type": "checkin_combo", "name": "Streak"},
        ],
        hidden_types,
    ) == [
        {"type": "message", "name": "Messages"},
    ]
