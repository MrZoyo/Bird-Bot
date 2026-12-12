# bot/utils/config.py
import asyncio
import copy
import logging
import os
import tempfile
from pathlib import Path
from string import Formatter
from typing import Any, Dict, Optional, Tuple

from ruamel.yaml import YAML

from .paths import project_path, resolve_project_path_string


def _format_fields(text: str):
    return {(field, spec, conversion) for _, field, spec, conversion in Formatter().parse(text) if field is not None}


def _merge_locale(base: dict, overrides: dict, fallback: dict, prefix: str) -> dict:
    """Apply compatible leaves without modifying the cached fallback or the files."""
    result = dict(base)
    for key, value in overrides.items():
        original = base.get(key, fallback.get(key))
        if isinstance(value, dict) and isinstance(original, dict):
            defaults = fallback.get(key)
            result[key] = _merge_locale(
                base.get(key, {}), value, defaults if isinstance(defaults, dict) else {}, f"{prefix}.{key}",
            )
            continue
        if isinstance(value, str) and isinstance(original, str):
            try:
                if _format_fields(value) == _format_fields(original):
                    result[key] = value
                    continue
            except ValueError:
                pass  # An unmatched brace invalidates only this key.
        logging.warning("Ignoring unknown or incompatible locale override %s.%s", prefix, key)
    return result


def _new_yaml() -> YAML:
    """Fresh round-trip YAML instance.

    ruamel.yaml's round-trip parser preserves comments and formatting so
    `save_config` can rewrite a YAML file without losing operator notes.
    A new instance per call avoids any shared-state concern between
    concurrent loads / saves.
    """
    yaml = YAML(typ='rt')
    yaml.preserve_quotes = True
    return yaml


class Config:
    _instance = None
    _MAIN_PATH_KEYS = (
        'logging_file',
        'keyword_log_file',
        'room_log_file',
        'db_path',
    )

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._configs: Dict[str, Any] = {}
            cls._instance._locales: Dict[Tuple[str, str], Any] = {}
            cls._instance._save_locks: Dict[str, asyncio.Lock] = {}
        return cls._instance

    # ---- Path helpers ---------------------------------------------------

    def _config_dir(self) -> Path:
        return Path(__file__).parent.parent / 'config'

    def _locales_dir(self) -> Path:
        return Path(__file__).parent.parent / 'locales'

    def get_yaml_path(self, config_name: str) -> Path:
        return self._config_dir() / f'{config_name}.yaml'

    def get_config_path(self, config_name: str = 'main') -> Path:
        return self.get_yaml_path(config_name)

    def config_exists(self, config_name: str = 'main') -> bool:
        return self.get_yaml_path(config_name).exists()

    # ---- Config load / get / reload ------------------------------------

    def load_config(
        self,
        config_name: str = 'main',
        silent: bool = False,
    ) -> Dict[str, Any]:
        """Load a config by name from ``bot/config/<name>.yaml``."""
        yaml_path = self.get_yaml_path(config_name)

        loaded: Any = None
        if yaml_path.exists():
            try:
                with open(yaml_path, 'r', encoding='utf-8') as f:
                    loaded = _new_yaml().load(f)
            except Exception as e:
                if not silent:
                    print(f"Could not parse YAML config {yaml_path}: {e}")
        elif config_name == 'main' and not silent:
            print(
                f"No config file found for '{config_name}' "
                f"(looked for {yaml_path.name}). Creating empty config."
            )

        self._configs[config_name] = loaded if loaded is not None else {}

        if config_name == 'main':
            self._verify_main_config()

        return self._configs[config_name]

    def _verify_main_config(self) -> None:
        # Schema-driven validation lives in bot.utils.config_schema (P1-4).
        # The schema function applies defaults in-place and returns a list
        # of warnings; we keep the pre-schema ``print`` path so operators
        # reading stdout / bot.log notice misconfigurations on boot.
        from bot.utils.config_schema import validate_main_config

        for warning in validate_main_config(self._configs['main']):
            print(warning)
        self._normalize_main_paths()

    def _normalize_main_paths(self) -> None:
        main_config = self._configs.get('main', {})
        if not isinstance(main_config, dict):
            return

        for key in self._MAIN_PATH_KEYS:
            value = main_config.get(key)
            if isinstance(value, (str, Path)) and str(value):
                main_config[key] = resolve_project_path_string(value)

    def get_config(
        self,
        config_name: str = 'main',
        silent: bool = False,
    ) -> Dict[str, Any]:
        if config_name not in self._configs:
            self.load_config(config_name=config_name, silent=silent)
        return self._configs[config_name]

    def reload_config(
        self,
        config_name: str = 'main',
        silent: bool = False,
    ) -> Dict[str, Any]:
        return self.load_config(config_name=config_name, silent=silent)

    def get_feature_flags(self) -> Dict[str, bool]:
        features = self.get_config('main').get('features', {})
        return features if isinstance(features, dict) else {}

    def is_feature_enabled(self, feature_name: str, default: bool = True) -> bool:
        features = self.get_feature_flags()
        if feature_name not in features:
            return default
        value = features[feature_name]
        if isinstance(value, bool):
            return value
        return False

    def reload_all(self) -> None:
        for config_name in list(self._configs.keys()):
            self.reload_config(config_name)

    def _save_lock(self, config_name: str) -> asyncio.Lock:
        lock = self._save_locks.get(config_name)
        if lock is None:
            lock = asyncio.Lock()
            self._save_locks[config_name] = lock
        return lock

    # ---- Locale (i18n) --------------------------------------------------

    def _default_locale(self) -> str:
        return self.get_config('main').get('locale', 'zh_CN')

    def get_locale(
        self,
        name: str,
        lang: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Load (and cache) a locale YAML from ``bot/locales/<lang>/<name>.yaml``.

        ``lang`` defaults to ``main.locale`` (falling back to ``zh_CN``).
        Missing files return an empty dict; callers should treat that as
        "no translation available" and fall back through i18n.t()'s chain.
        """
        lang = lang or self._default_locale()
        key = (lang, name)
        if key not in self._locales:
            self._locales[key] = self._load_locale(lang, name)
        return self._locales[key]

    @staticmethod
    def _read_locale(path: Path) -> dict:
        if not path.is_file():
            return {}
        try:
            with open(path, 'r', encoding='utf-8') as f:
                tree = _new_yaml().load(f)
            if not isinstance(tree, dict):
                raise ValueError("Expected a mapping")
            return tree
        except Exception as exc:
            logging.warning("Cannot load locale %s (%s)", path, type(exc).__name__)
            return {}

    def _load_locale(self, lang: str, name: str) -> Dict[str, Any]:
        base = self._read_locale(self._locales_dir() / lang / f'{name}.yaml')
        overrides = self._read_locale(project_path('local', 'locales', lang, f'{name}.yaml'))
        if not overrides:
            return base
        fallback = self.get_locale(name, 'zh_CN') if lang != 'zh_CN' else {}
        return _merge_locale(base, overrides, fallback, f'{lang}/{name}')

    def reload_locale(
        self,
        name: str,
        lang: Optional[str] = None,
    ) -> Dict[str, Any]:
        lang = lang or self._default_locale()
        self._locales.pop((lang, name), None)
        return self.get_locale(name, lang)

    # ---- Async save (P2-3 unified writer) -------------------------------

    async def save_config(
        self,
        config_name: str,
        data: Optional[Dict[str, Any]] = None,
        *,
        reload: bool = True,
    ) -> Dict[str, Any]:
        """Atomically write a config to YAML.

        - Round-trips through ruamel.yaml so comments and formatting
          survive (this matters because `.yaml.example` templates carry
          ops-facing comments that must not be clobbered).
        - Writes to a sibling tempfile then ``os.replace`` for crash-safe
          swap: a half-written YAML file cannot be observed.
        - When ``data`` is None, the current in-memory config is written
          back (useful after mutating ``self._configs[name]`` in place).
        - When ``reload`` is True (default), re-reads the file so callers
          immediately see the canonical parsed form.
        """
        yaml_path = self.get_yaml_path(config_name)
        yaml_path.parent.mkdir(parents=True, exist_ok=True)

        async with self._save_lock(config_name):
            payload = data if data is not None else self._configs.get(config_name, {})
            snapshot = copy.deepcopy(payload)

            def _write() -> None:
                fd, tmp_path = tempfile.mkstemp(
                    prefix=f'.{config_name}.',
                    suffix='.yaml',
                    dir=str(yaml_path.parent),
                )
                try:
                    with os.fdopen(fd, 'w', encoding='utf-8') as f:
                        _new_yaml().dump(snapshot, f)
                    os.replace(tmp_path, yaml_path)
                except Exception:
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
                    raise

            await asyncio.to_thread(_write)

            if reload:
                self.load_config(config_name=config_name)
            return self._configs.get(config_name, {})


# Create a singleton instance
config = Config()
