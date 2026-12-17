"""The runtime analyzer: named packages of a coresoftware checkout rebuilt with UBSan, a chain run on the cluster, the
runtime errors reported by package and Fun4All module. Design: docs/design/2026-12-14-runtime-analyzer-design.md."""

from csdebug.runtime.run import main  # noqa: E402,F401 (csdebug runtime: the cli calls csdebug.runtime.main)
