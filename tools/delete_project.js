// 删除离线库里的工程副本（用于清理探针导入的同名旧工程，避免重复导入报错）。
// __CLI__.args: { uuid }
const uuid = __CLI__.args.uuid;
let ok = null;
let error = null;
try {
  ok = await eda.dmt_Project.deleteProject(uuid);
} catch (e) {
  error = String((e && e.message) || e);
}
return { uuid, deleted: ok, error };