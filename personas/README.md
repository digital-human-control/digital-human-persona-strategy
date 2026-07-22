# personas/

存放正式上线角色的 `PersonaConstraints` 实例文件（`<persona_id>.yaml`），由
`persona_schema.loader.save_persona()` / `load_persona()` 读写。

**`examples/` 子目录下的文件是示例/测试数据，不是正式角色**——`examples/` 之外、
这个目录顶层的文件才会被当作正式上线角色扫描加载。新增正式角色时不要放进
`examples/`；新增示例/联调用的假角色时不要放在顶层。
