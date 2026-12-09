"""The configuration as readable YAML (for keeping it in Git) and a safe reader for it.

The file is the same data as the JSON export, but ordered the same way every time and without the export time and the program version,
so a second export of an unchanged system gives an identical file and `git diff` only shows real changes.  Secrets stay masked (********)."""
import json

import yaml

VOLATILE = ("exported", "app_version", "app")
HEADER = ("# Quaywatch configuration.  Keep it in Git; apply it again in Settings > Backup (or when you move to a new server).\n"
          "# Applying only adds and updates things, it never deletes.  Secrets are not in this file; a masked value (********) keeps the stored secret.\n"
          "# Docker containers are listed only when you changed something about them (limits, parent, tags ...).\n")


class _Loader(yaml.SafeLoader):
    """SafeLoader without aliases (&a / *a): a small file with nested aliases can otherwise grow to gigabytes."""
    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise yaml.YAMLError("aliases (&name / *name) are not allowed in a configuration file")
        return super().compose_node(parent, index)


class _Dumper(yaml.SafeDumper):
    def ignore_aliases(self, data):
        return True


def _str(dumper, value):
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style="|" if "\n" in value and value.strip() == value.rstrip("\n").lstrip() else None)


_Dumper.add_representer(str, _str)


def _by_name(items, key="name"):
    return sorted(items, key=lambda x: str(x.get(key, "")).lower())


def normalize(data):
    """A copy of the export that is the same for the same configuration: no volatile keys, lists sorted by name, settings sorted by key."""
    out = {k: v for k, v in data.items() if k not in VOLATILE}
    out["devices"] = sorted(out.get("devices") or [], key=lambda d: (str(d.get("source", "")), str(d.get("name", "")).lower(), str(d.get("ext_id", ""))))
    for k in ("notifications", "alert_rules", "maintenance", "schedules", "hosts"):
        out[k] = _by_name(out.get(k) or [])
    for k in ("settings", "limits"):
        out[k] = dict(sorted((out.get(k) or {}).items()))
    return out


def dump(data):
    body = yaml.dump(json.loads(json.dumps(normalize(data))), Dumper=_Dumper, sort_keys=False, allow_unicode=True, default_flow_style=False, width=110)
    return HEADER + body


def load(text):
    """Parse YAML (JSON is YAML too). Raises ValueError with a readable message."""
    try:
        data = yaml.load(text, Loader=_Loader)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f" (line {mark.line + 1})" if mark else ""
        raise ValueError(f"this is not valid YAML{where}: {getattr(e, 'problem', None) or e}"[:200])
    if not isinstance(data, dict):
        raise ValueError("the file must contain a mapping (key: value) at the top level")
    return json.loads(json.dumps(data, default=str))      # dates and other YAML-only types become plain JSON values
