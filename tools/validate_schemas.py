#!/usr/bin/env python3
"""
Validates every JSON schema against its example and checks the routing decision catalogue.

Run from the repository root: python tools/validate_schemas.py
"""
import json
import os
import sys

import jsonschema

SCHEMA_FIXTURE_MAP = [
    ("schemas/event.schema.json", "schemas/examples/example_event.json"),
    ("schemas/fact.schema.json", "schemas/examples/example_fact.json"),
    ("schemas/episode.schema.json", "schemas/examples/example_episode.json"),
    ("schemas/relation.schema.json", "schemas/examples/example_relation.json"),
    ("schemas/index_job.schema.json", "schemas/examples/example_index_job.json"),
    ("schemas/config.schema.json", "schemas/examples/example_config.json"),
]

def validate_schemas_and_fixtures():
    print("=== Schema validation ===")
    all_passed = True

    # 1. Validate Schema and Fixture pairs
    for schema_path, fixture_path in SCHEMA_FIXTURE_MAP:
        if not os.path.exists(schema_path):
            print(f"FAILED: Missing schema {schema_path}")
            all_passed = False
            continue
        if not os.path.exists(fixture_path):
            print(f"FAILED: Missing fixture {fixture_path}")
            all_passed = False
            continue

        with open(schema_path, "r", encoding="utf-8") as sf:
            schema = json.load(sf)
        with open(fixture_path, "r", encoding="utf-8") as ff:
            fixture = json.load(ff)

        try:
            # Check schema itself is valid Draft 2020-12
            validator_cls = jsonschema.validators.validator_for(schema)
            validator_cls.check_schema(schema)

            # Validate fixture against schema
            jsonschema.validate(instance=fixture, schema=schema)
            print(f" [PASS] Schema & Fixture: {os.path.basename(schema_path)} <-> {os.path.basename(fixture_path)}")
        except jsonschema.exceptions.ValidationError as e:
            print(f" [FAIL] Validation error in {fixture_path} against {schema_path}: {e.message}")
            all_passed = False
        except jsonschema.exceptions.SchemaError as e:
            print(f" [FAIL] Schema error in {schema_path}: {e.message}")
            all_passed = False

    # 2. Validate Routing Decisions Catalog
    catalog_path = "schemas/examples/routing_decisions.json"
    if os.path.exists(catalog_path):
        with open(catalog_path, "r", encoding="utf-8") as f:
            catalog = json.load(f)
        idx_count = len(catalog.get("indexing_decisions", []))
        ret_count = len(catalog.get("retrieval_decisions", []))
        print(f" [PASS] Routing Decisions Catalog: {idx_count} indexing signals, "
              f"{ret_count} retrieval intents categorized")
        if idx_count < 7 or ret_count < 6:
            print(" [FAIL] Incomplete routing decisions catalog")
            all_passed = False
    else:
        print(f" [FAIL] Missing routing decisions catalog: {catalog_path}")
        all_passed = False

    # 3. Verify Required Documentation Files
    required_docs = [
        "docs/design/vision.md",
        "docs/design/system-design.md",
        "docs/design/threat-model.md",
        "docs/design/capability-levels.md",
        "docs/design/vocabulary.md",
        "docs/design/decisions/0001-architecture-freeze.md",
    ]
    for doc in required_docs:
        if os.path.exists(doc) and os.path.getsize(doc) > 0:
            print(f" [PASS] Documentation verified: {doc}")
        else:
            print(f" [FAIL] Missing or empty doc: {doc}")
            all_passed = False

    if all_passed:
        print("\nAll schemas, examples and design documents verified.")
        return 0
    else:
        print("\nMilestone M00 validation FAILED.")
        return 1

if __name__ == "__main__":
    sys.exit(validate_schemas_and_fixtures())
