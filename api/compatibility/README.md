# Preserved booking contract

The 0.1.0 OpenAPI file was preserved before the optional booking-notes change. It comes from repository commit 55b56c2d20ef59d4e6da89ccad1ba012c112ff1e.

Its SHA-256 after normalizing line endings to LF is c6350c306ab7c864068a8dc1e72f531579315e494a1e426ea428c099897bc941.

The client in scripts/legacy_booking_client.py reads this file and sends the earlier slotId/service request. It validates booking and listing responses against the original strict schemas. The current 0.2.0 contract is api/openapi.yaml relative to the repository root.

Run python -m scripts.verify_contract_evolution for the current server. The --upgrade option first books against a running 0.1.0 image and then builds/migrates the current code. The --restart option additionally verifies retained-volume recreation. Use the dedicated test command in README for repeatable populated-schema migration checks.
