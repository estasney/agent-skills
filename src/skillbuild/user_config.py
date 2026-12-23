from typing import Literal, get_args, get_origin

from agent_skills_mcp.models.settings import UserSettings
from skillbuild.models import UserConfig


def build_user_config_option(key: str) -> dict[str, object]:
    field = UserSettings.model_fields[key]
    match field.annotation, get_origin(field.annotation):
        case (annotation, _) if annotation is bool:
            kind_fields: dict[str, object] = {"type": "boolean"}
        case (annotation, origin) if origin is Literal:
            kind_fields = {"type": "string", "options": list(get_args(annotation))}
        case _:
            kind_fields = {"type": "string"}
    return {
        **kind_fields,
        "title": field.title,
        "description": field.description,
        "required": True,
        "default": field.default,
    }


def build_user_settings_env(user_config: UserConfig, keys: list[str]) -> dict[str, str]:
    return {f"AGENT_SKILLS_USER_SETTINGS__{key.upper()}": user_config.reference.replace("{key}", key) for key in keys}
