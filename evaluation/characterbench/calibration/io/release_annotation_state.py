"""人工决定 annotation state 的独立 production CLI（Issue #24 Phase A）。

用法：

    python -m evaluation.characterbench.calibration.io.release_annotation_state \
        --a1-audit-manifest <current-manifest.json> \
        --decision-artifact <completed_decisions.json> \
        --batch1 <batch1.json> \
        --batch2 <batch2.json> \
        --sequence <N>

本入口先验证显式 A1 operation anchor 仍等于当前 canonical authority，再只读三份原始
字节并组合两个既有 API：

``ingest_completed_decision_artifact`` → ``release_annotation_state_v1``。

它不接受 calibration build 的输入/私有输出参数，也不接受 public output override；因此
“尚无人工决定”与“已按字节身份摄入决定”仍是两个独立生命周期。写盘、序列化、摘要、
privacy gate 与 visibility→root 绑定全部留在既有 release seam 中。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import release
from .decision_snapshot import ingest_completed_decision_artifact


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="release-calibration-annotation-state",
        description=(
            "摄入 completed decision artifact 与两份已发布私有批次的原始字节，"
            "并把 annotation preview.N/final 写入仓库冻结的公开位置。"
        ),
    )
    parser.add_argument(
        "--a1-audit-manifest",
        required=True,
        help=(
            "本次 release 的显式 A1 operation anchor；必须等于当前 canonical "
            "release authority"
        ),
    )
    parser.add_argument(
        "--decision-artifact",
        required=True,
        help="completed_decisions.json 路径",
    )
    parser.add_argument("--batch1", required=True, help="已发布 batch1.json 路径")
    parser.add_argument("--batch2", required=True, help="已发布 batch2.json 路径")
    parser.add_argument(
        "--sequence",
        required=True,
        type=int,
        help="pending snapshot 的 preview 序号；完成状态仍由既有 API 发布为 final",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    try:
        # 原始字节读取与完整摄入都在诊断边界内：底层异常可能携带 evidence span 或
        # candidate identity，生产 CLI 只输出既有白名单错误类别。
        with release.diagnostic_boundary("人工决定 artifact 读取与摄入"):
            # 两个 module entrypoint 共用 release 模块里的同一条 canonical authority
            # 校验；annotation 生命周期不另行解析 metadata，也不把显式 anchor 当版本权威。
            release._load_current_a1_release_authority(
                Path(args.a1_audit_manifest)
            )
            decision_bytes = Path(args.decision_artifact).read_bytes()
            batch1_bytes = Path(args.batch1).read_bytes()
            batch2_bytes = Path(args.batch2).read_bytes()
            snapshot = ingest_completed_decision_artifact(
                decision_bytes,
                batch1_bytes=batch1_bytes,
                batch2_bytes=batch2_bytes,
                where="release_annotation_state_cli",
            )

        release.release_annotation_state_v1(snapshot, sequence=args.sequence)
    except (release.SafeReleaseError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
