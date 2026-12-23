"""Trial-only pins for the four original 49df6caf downloads. No promotion."""
from release_preview import ACCEPTED as ORIGINAL, rollback_asset
CURRENT_ROLLBACK = "snapshot-49df6ca"
ACCEPTED = {**ORIGINAL, CURRENT_ROLLBACK: (51296588716, {'windows-x64': '7cc58d3331a498f4637f07d84e662915704041d93842890896ef487d0dd12c60', 'linux-x64': '3e1be1581356051de1caa6ecab0783b2d5946f0b6b84363e0c62d0f5b79b63d1', 'macos-arm64': '980076eef3f995a3a8abbf16984afb9e8f5e69012b8cf7524e4e9a93e805fd2f', 'macos-x64': 'b401c3091d4e586d16668d2cc3dd85557366c0ae9adabf7cccb438c5110e4bcf'})}
