#!/usr/bin/env python3
"""Fail when a chart upgrade changes immutable StatefulSet fields.

Kubernetes rejects in-place updates to these fields, so a chart release that
changes them looks valid to `helm lint` / `helm template` but breaks every
`helm upgrade`. The caller renders the previous release and the current chart
with the same release name and namespace, then passes both manifests here.

`revisionHistoryLimit` is immutable on Kubernetes <= 1.32 (restored by the
apiserver on update only since 1.33), so it is checked conservatively for the
chart's declared `kubeVersion`.
"""

import sys

import yaml

IMMUTABLE_FIELDS = (
    "selector",
    "serviceName",
    "podManagementPolicy",
    "revisionHistoryLimit",
    "volumeClaimTemplates",
)

# Fields the apiserver defaults before comparing on update; without this,
# omitting a default value and writing it explicitly would be reported as a
# change even though Kubernetes treats both objects as equal.
DEFAULTS = {
    "serviceName": "",
    "podManagementPolicy": "OrderedReady",
    "revisionHistoryLimit": 10,
}


def load_statefulsets(path):
    with open(path, encoding="utf-8") as handle:
        documents = [item for item in yaml.safe_load_all(handle) if item]

    result = {}
    for document in documents:
        if not isinstance(document, dict) or document.get("kind") != "StatefulSet":
            continue
        metadata = document.get("metadata") or {}
        name = metadata.get("name")
        if not name:
            raise ValueError(f"{path}: StatefulSet 缺少 metadata.name")
        namespace = metadata.get("namespace") or ""
        key = f"{namespace}/{name}" if namespace else name
        if key in result:
            raise ValueError(f"{path}: StatefulSet 重复：{key}")
        result[key] = document
    return result


def normalize(field, value):
    if field in ("serviceName", "podManagementPolicy") and value == "":
        return DEFAULTS[field]
    if field in DEFAULTS and value is None:
        return DEFAULTS[field]
    return value


def dump(value):
    text = yaml.safe_dump(value, default_flow_style=False, sort_keys=True).strip()
    # yaml.safe_dump adds a document-end marker for scalars, which looks like
    # a truncated diff in CI output.
    if text.endswith("\n..."):
        text = text[:-4].rstrip()
    return text


def main(argv):
    if len(argv) != 3:
        print(f"usage: {argv[0]} <previous-manifest.yaml> <current-manifest.yaml>", file=sys.stderr)
        return 2

    try:
        previous = load_statefulsets(argv[1])
        current = load_statefulsets(argv[2])
    except (OSError, yaml.YAMLError, ValueError) as error:
        print(f"无法读取 StatefulSet 清单：{error}", file=sys.stderr)
        return 2

    failures = []
    removed = []
    for name, old in previous.items():
        new = current.get(name)
        if new is None:
            removed.append(name)
            print(
                f"warning: {name}: StatefulSet 在新 chart 中不存在（删除或重命名）。"
                "请确认 PVC 与数据保留策略；该变化不会因不可变字段导致 upgrade 失败。",
                file=sys.stderr,
            )
            continue

        old_spec = old.get("spec") or {}
        new_spec = new.get("spec") or {}
        for field in IMMUTABLE_FIELDS:
            before = normalize(field, old_spec.get(field))
            after = normalize(field, new_spec.get(field))
            if before == after:
                continue
            before_text = dump(before).replace("\n", "\n    ")
            after_text = dump(after).replace("\n", "\n    ")
            failures.append(
                f"{name}.spec.{field} changed\n"
                f"  previous:\n    {before_text}\n"
                f"  current:\n    {after_text}"
            )

    added = sorted(set(current) - set(previous))
    if added:
        print(f"note: new StatefulSet(s): {', '.join(added)}")

    if failures:
        print("StatefulSet immutable fields changed; an in-place `helm upgrade` will fail.", file=sys.stderr)
        print("Keep the existing value, or document the delete/recreate step before releasing.", file=sys.stderr)
        if any("revisionHistoryLimit" in failure for failure in failures):
            print("`revisionHistoryLimit` is checked because the chart supports Kubernetes <= 1.32.", file=sys.stderr)
        for failure in failures:
            print(f"\n- {failure}", file=sys.stderr)
        return 1

    suffix = f"; removed/renamed: {', '.join(removed)}" if removed else ""
    print(f"OK: no immutable StatefulSet changes ({len(previous)} previous StatefulSet(s) checked){suffix}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
