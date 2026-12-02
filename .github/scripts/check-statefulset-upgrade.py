#!/usr/bin/env python3
"""Fail when a chart upgrade changes immutable StatefulSet fields.

Kubernetes rejects in-place updates to these fields, so a chart release that
changes them looks valid to `helm lint` / `helm template` but breaks every
`helm upgrade`. The caller renders the previous release and the current chart
with the same release name and namespace, then passes both manifests here.
"""

import sys

import yaml

# Fields that may not change on an existing StatefulSet.
IMMUTABLE_FIELDS = (
    "selector",
    "serviceName",
    "podManagementPolicy",
    "volumeClaimTemplates",
)


def load_statefulsets(path):
    with open(path, encoding="utf-8") as handle:
        documents = [item for item in yaml.safe_load_all(handle) if item]
    return {
        document["metadata"]["name"]: document
        for document in documents
        if document.get("kind") == "StatefulSet"
    }


def dump(value):
    return yaml.safe_dump(value, default_flow_style=False, sort_keys=True).strip()


def main(argv):
    if len(argv) != 3:
        print(f"usage: {argv[0]} <previous-manifest.yaml> <current-manifest.yaml>", file=sys.stderr)
        return 2

    previous = load_statefulsets(argv[1])
    current = load_statefulsets(argv[2])
    failures = []

    for name, old in previous.items():
        new = current.get(name)
        if new is None:
            failures.append(f"{name}: StatefulSet is missing from the new chart")
            continue
        for field in IMMUTABLE_FIELDS:
            before = old.get("spec", {}).get(field)
            after = new.get("spec", {}).get(field)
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
        print("Add an explicit upgrade path (keep the existing value, or recreate the", file=sys.stderr)
        print("StatefulSet with an orphan/delete step) and document it before releasing.", file=sys.stderr)
        for failure in failures:
            print(f"\n- {failure}", file=sys.stderr)
        return 1

    print(f"OK: {len(previous)} StatefulSet(s) keep their immutable fields")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
