# Third-party provenance

Adapted components from https://github.com/Melodieshusband/MoonVeil-Deobfuscator
Commit: 8be5345437cfb5bcf2a9883dedbf0e24e3e3fe4a
Author/copyright: Melodieshusband, 2026.
License: Apache License 2.0; the complete license is in LICENSE in this directory.

Only parser/emitter, initializer interpreter, handler/layout analysis and static
lifting modules are included. The upstream main entry, native Luau binaries,
innerdump/runtime-stage code and upload/service integrations are NOT included.

Modifications: package-relative imports, removed import-time recursion changes,
removed script-only entry blocks, unambiguous three-digit byte escapes,
unclassified handlers become UNKNOWN rather than silently NOP, explicit profiles
cannot fall back to sample-specific opcode/closure mappings, and decrypt-prefix
inference is reported instead of silently assuming the reference sample's prefix.
Version 0.4 additionally preserves pre-remapping jump targets, rejects out-of-range
targets instead of clamping them to exit, and handles empty instruction lists in
validation. New operand-role checking and experimental staged extraction live in
the parent moonveil package, not in the upstream native-runtime pipeline.

The upstream output is heuristic. Our wrapper records unresolved stages and refuses
to certify complete recovery. This does not represent upstream authors endorsing
this project, its results, or universal MoonVeil compatibility.

Version 0.9 additionally avoids invalid reserved-word/non-ASCII dot-field emission
and inserts statement separators before leading parenthesized expressions to
preserve Lua statement boundaries during cleanup/export.

Version 0.12 additionally routes string interpretation through the parent's
byte-preserving UTF-8 Lua literal reader, parenthesizes literal call/method
receivers, preserves right-associative binary operators and disambiguates
nested unary-minus tokens. These are local adaptations, not upstream claims.

Additional local changes: removed Python comments/docstrings and lowercased
project-defined Python identifiers; the license and provenance notices are
preserved separately in this directory.
