from pathlib import Path

from ruamel.yaml import YAML

from bot.main import COG_SPECS, build_intents


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = PROJECT_ROOT / "bot" / "config"
LOCALE_DIR = PROJECT_ROOT / "bot" / "locales" / "zh_CN"


def load_yaml(path: Path):
    yaml = YAML(typ="safe")
    with path.open("r", encoding="utf-8") as handle:
        return yaml.load(handle)


def test_config_examples_parse_as_yaml_mappings():
    examples = sorted(CONFIG_DIR.glob("*.yaml.example"))

    assert examples, "bot/config should ship YAML templates"

    for path in examples:
        data = load_yaml(path)
        assert isinstance(data, dict), f"{path} should parse to a mapping"


def test_ban_spam_defense_defaults_and_dm_security_notice():
    ban_config = load_yaml(CONFIG_DIR / "ban.yaml.example")
    ban_locale = load_yaml(LOCALE_DIR / "ban.yaml")

    assert ban_config["spam_defense"]["tempban_duration"] == "1d"
    assert ban_config["spam_defense"]["delete_message_seconds"] == 3600
    assert "多重认证" in ban_locale["tempban_dm_description"]


def test_cog_specs_match_feature_flags_and_config_templates():
    main_config = load_yaml(CONFIG_DIR / "main.yaml.example")
    feature_flags = set(main_config["features"])
    spec_features = {spec["feature"] for spec in COG_SPECS}

    assert spec_features == feature_flags

    for spec in COG_SPECS:
        for config_name in spec["required_configs"]:
            assert (CONFIG_DIR / f"{config_name}.yaml.example").exists()


def test_gateway_intents_are_explicit_and_minimal():
    intents = build_intents()

    assert intents.members is True
    assert intents.message_content is True
    assert intents.voice_states is True
    assert intents.guild_messages is True
    assert intents.guild_reactions is True
    assert intents.presences is False
