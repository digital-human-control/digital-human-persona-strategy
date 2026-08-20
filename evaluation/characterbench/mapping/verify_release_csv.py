"""
evaluation.characterbench.mapping.verify_release_csv

发布前对真实数据完整跑一遍并做校验——不是单元测试的一部分（单元测试要
保持小而快，用构造数据），这个脚本专门用于发布前手动/CI发布步骤里跑，
覆盖单元测试覆盖不到的"真实规模、真实内容"这一层：

  - CSV全部5个列表字段、每一行都能被json.loads()正确解析
  - 正序/倒序输入产出的candidates.json字节级一致
  - auto_mapped候选数量和版本化快审记录(auto_mapped_audit.json)对得上，
    不存在没有被人工/审核流程看过的新auto_mapped候选

审计产物按 `#69` A1 移出了版本控制：它的 34 条记录逐条含数据集派生标识，不能作为
普通仓库资产存在。资产身份（schema/artifact 版本、sha256、聚合计数、允许的消费入口）
登记在 preprocessing/private_asset_registry.json，内容本身留在 gitignored 的私有区。

用法：
    python -m evaluation.characterbench.mapping.verify_release_csv \
        data/characterbench/processed/all_processed_records.json \
        --audit-file data/characterbench/private/auto_mapped_audit.json
"""
from __future__ import annotations

import argparse
import csv
import json
import tempfile
from pathlib import Path

from .run_layer1 import run

# 必须与 run_layer1 写 CSV 时的 _list_fields 完全一致。两处名单一旦不同步，
# 门禁就会对没被 JSON 编码的那一列误报通过——mapping_risk_flags 正是这样漏掉的。
_LIST_FIELDS = ("source_record_uids", "source_domains", "source_annotation_scores",
                 "source_fact_texts", "segment_indices", "mapping_risk_flags")

#: canonical 默认路径指向 gitignored 私有区，`--audit-file` 仍可注入。
#:
#: 两件事都必须成立，与 private_assets 的第一条硬规则同源：写死私有位置会让 CI 连
#: 合成测试都跑不了；而完全去掉默认值，则等于把「发布前必须核对审计记录」变成一句
#: 需要人记得的口头约定。文件缺失时 _verify_auto_mapped_against_audit() 直接判为
#: problem（exit 1），不退回任何 fallback。
_AUDIT_FILE = (
    Path(__file__).resolve().parents[3]
    / "data"
    / "characterbench"
    / "private"
    / "auto_mapped_audit.json"
)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_path", type=Path, help="A1 预处理产出的 JSON 数据文件")
    parser.add_argument(
        "--audit-file",
        type=Path,
        default=_AUDIT_FILE,
        help=f"版本化审计文件，默认：{_AUDIT_FILE}",
    )
    return parser.parse_args(argv)


def _verify_csv_list_fields(output_dir: Path) -> list[str]:
    problems = []
    with (output_dir / "layer1_candidates.csv").open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for i, row in enumerate(rows):
        for field_name in _LIST_FIELDS:
            try:
                parsed = json.loads(row[field_name])
                if not isinstance(parsed, list):
                    problems.append(f"第{i}行 {field_name} 解析结果不是list: {row[field_name]!r}")
            except json.JSONDecodeError as e:
                problems.append(f"第{i}行 {field_name} 无法json.loads(): {row[field_name]!r} ({e})")
    return problems


def _verify_determinism(input_path: Path) -> list[str]:
    """之前只比较了candidates.json一个文件。CSV/summary/预览YAML理论上
    应该同样字节级一致（都是从同一份去重后的candidates.json派生的），
    但没有代码守住这件事——只是靠人工额外diff确认过，回归发生时不会被
    自动发现。现在把这几类产物全部纳入比较范围。"""
    records = json.loads(input_path.read_text(encoding="utf-8"))
    problems: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        forward_in = tmp / "forward.json"
        forward_in.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
        reversed_in = tmp / "reversed.json"
        reversed_in.write_text(json.dumps(list(reversed(records)), ensure_ascii=False), encoding="utf-8")
        forward_out = tmp / "forward_out"
        reversed_out = tmp / "reversed_out"
        run(forward_in, forward_out)
        run(reversed_in, reversed_out)

        # read_bytes 不是 read_text：**文本模式读会做 universal newlines**，
        # 把 \r\n 和 \n 都读成 \n，于是两份只差行尾的文件在这里比出「相同」，
        # 而它们的 SHA-256 不同。这条检查一直自称「字节级一致」，实现却是
        # 换行不敏感的——正是 #41 要消除的那类盲区，验证器自己也有。
        for flat_file in ("layer1_candidates.json", "layer1_candidates.csv", "layer1_summary.json"):
            fwd_bytes = (forward_out / flat_file).read_bytes()
            rev_bytes = (reversed_out / flat_file).read_bytes()
            if fwd_bytes != rev_bytes:
                problems.append(f"正序/倒序输入产出的{flat_file}不是字节级一致——确定性保证被破坏了")

        fwd_previews = sorted((forward_out / "personas_preview").glob("*.yaml"))
        rev_previews = sorted((reversed_out / "personas_preview").glob("*.yaml"))
        fwd_names = [p.name for p in fwd_previews]
        rev_names = [p.name for p in rev_previews]
        if fwd_names != rev_names:
            problems.append(
                f"正序/倒序输入产出的personas_preview文件名列表不一致: {fwd_names} vs {rev_names}"
            )
        else:
            for fwd_p, rev_p in zip(fwd_previews, rev_previews):
                if fwd_p.read_bytes() != rev_p.read_bytes():   # 同上，不用 read_text
                    problems.append(f"正序/倒序输入产出的personas_preview/{fwd_p.name}不是字节级一致")
    return problems


#: 审计资产的 schema 版本。资产按 `#69` A1 移出版本控制后，注册表里那条登记的
#: `schema_version` 必须锚在**实际校验它的这一处**，否则两处各写各的，注册表会慢慢
#: 变成一份「曾经是这样」的文档。校验形状由下面的 _REQUIRED_AUDIT_FIELDS 与
#: _ALLOWED_REVIEWER_TYPES 共同定义。
AUTO_MAPPED_AUDIT_SCHEMA_VERSION = "auto_mapped_audit_v0.1"

_ALLOWED_REVIEWER_TYPES = frozenset({"ai_assisted_code_review", "human_review"})
_REQUIRED_AUDIT_FIELDS = ("mapping_candidate_id", "audit_decision", "reviewer_type", "reviewer",
                          "review_timestamp", "note")


def _verify_auto_mapped_against_audit(
    output_dir: Path,
    audit_file: Path | None = None,
) -> tuple[list[str], list[str]]:
    """之前只查"在不在审计文件里"和"是不是曾被标rejected"，没有查当前的
    audit_decision是不是真的等于"approved"——把一条记录的decision悄悄改成
    "needs_review"或者随便一个拼写错误，之前的版本照样报"全部通过"。
    现在对每一条当前auto_mapped候选都做严格核对：必须恰好有1条审计记录、
    decision必须精确等于"approved"、reviewer_type必须在允许的枚举里、
    必需字段不能缺。

    返回 (problems, warnings)：problems导致发布失败(exit 1)，warnings只提示
    不拦截——审计文件里存在"当前已经不在auto_mapped集合里"的旧记录属于
    warnings，不是安全问题（规则收紧后这条候选变成needs_review了，旧的
    approved记录只是没清理，不代表现在有什么被隐藏的风险），没必要因为
    这种账目不干净就卡住发布，但也不该完全没人提醒，放任审计文件无限累积
    失效记录。
    """
    problems: list[str] = []
    warnings: list[str] = []
    audit_file = _AUDIT_FILE if audit_file is None else audit_file
    candidates = json.loads((output_dir / "layer1_candidates.json").read_text(encoding="utf-8"))
    auto_ids = {c["mapping_candidate_id"] for c in candidates if c["mapping_status"] == "auto_mapped"}

    if not audit_file.exists():
        return ([f"{audit_file} 不存在，无法核对auto_mapped候选是否都经过审计——"
                 f"发布前先人工审计新出现的auto_mapped候选，把结论写进这个文件"], [])

    audit_records = json.loads(audit_file.read_text(encoding="utf-8"))
    audit_by_id: dict[str, list[dict]] = {}
    for record in audit_records:
        audit_by_id.setdefault(record.get("mapping_candidate_id"), []).append(record)

    for candidate_id in sorted(auto_ids):
        records = audit_by_id.get(candidate_id, [])
        if len(records) != 1:
            problems.append(f"{candidate_id} 应恰好有1条审计记录，实际有{len(records)}条")
            continue

        record = records[0]
        missing_fields = [f for f in _REQUIRED_AUDIT_FIELDS if not record.get(f)]
        if missing_fields:
            problems.append(f"{candidate_id} 审计记录缺少必需字段: {missing_fields}")
            continue

        decision = record["audit_decision"]
        if decision != "approved":
            problems.append(f"{candidate_id} 当前仍为auto_mapped，但审计结论是{decision!r}，不是'approved'")

        reviewer_type = record["reviewer_type"]
        if reviewer_type not in _ALLOWED_REVIEWER_TYPES:
            problems.append(
                f"{candidate_id} 的reviewer_type={reviewer_type!r} 不在允许枚举{sorted(_ALLOWED_REVIEWER_TYPES)}内"
            )

    audit_ids = set(audit_by_id.keys())
    extra_audit_ids = audit_ids - auto_ids
    if extra_audit_ids:
        warnings.append(
            f"审计文件里有{len(extra_audit_ids)}条记录对应的候选已经不在当前auto_mapped集合里"
            f"（规则变化后这些候选可能变成了needs_review，审计文件没有同步清理）: "
            f"{sorted(extra_audit_ids)}"
        )

    return problems, warnings


def main(input_path: Path, audit_file: Path | None = None) -> int:
    all_problems: list[str] = []
    all_warnings: list[str] = []

    with tempfile.TemporaryDirectory() as tmp:
        output_dir = Path(tmp) / "release_check_out"
        run(input_path, output_dir)
        all_problems += _verify_csv_list_fields(output_dir)
        audit_problems, audit_warnings = _verify_auto_mapped_against_audit(
            output_dir,
            audit_file=audit_file,
        )
        all_problems += audit_problems
        all_warnings += audit_warnings

    all_problems += _verify_determinism(input_path)

    if all_warnings:
        print(f"提示（不影响发布，建议清理）：")
        for w in all_warnings:
            print(f"  - {w}")

    if all_problems:
        print(f"发布前校验发现 {len(all_problems)} 个问题：")
        for p in all_problems:
            print(f"  - {p}")
        return 1

    print("发布前校验全部通过：CSV列表字段可解析、auto_mapped候选均有审计记录、正反序输出字节级一致。")
    return 0


if __name__ == "__main__":
    args = _parse_args()
    raise SystemExit(main(args.input_path, audit_file=args.audit_file))
