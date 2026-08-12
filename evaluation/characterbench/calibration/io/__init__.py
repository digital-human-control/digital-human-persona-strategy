"""A3-MC 校准产物的序列化与落盘层。

## 这个子包是边界门禁**唯一**获准的开口

`test_calibration_boundary.py` 用**非递归** glob 扫 `calibration/*.py`，`io/` 因此天然
落在三层门禁之外；`_ALLOWED_PYTHON_SUBPACKAGES` 把这件事写成了显式合同，其他子包一律
不许存在——否则任何人都能靠"新建一个子目录"把代码搬到扫描范围外。

**代价是这里没有自动门禁，纪律只能靠人。** 两条：

1. **core 不得反向依赖本子包。** 方向是 `io → core`，反过来会让"纯内存 core"只剩目录
   约定（`test_core_module_does_not_depend_on_io_subpackage` 守这一头）。
2. **进本子包的理由必须是真的需要 `json` 或文件系统**，不是"和别的序列化代码放一起
   比较整齐"。纯身份算法留在 core，那里有自动门禁——`candidate_id_digest_v1` 就在
   `calibration/candidate_identity.py`，不在这里。

## 不 re-export

保持空的公开面。消费方按模块显式 import，免得 `io` 这个名字（它还和标准库同名）变成
一个什么都往里塞的门厅。
"""
