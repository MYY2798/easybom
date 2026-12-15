// 导入本地 .epro2 / .eprj2 工程包到离线客户端库，返回离线工程 uuid。
// __CLI__.args:
//   uri         工程包绝对路径（.epro2 / .eprj2）
//   folderPath  离线工程保存的根目录（仅用于工程归类，不生成磁盘文件夹）
//   fileType    工程类型，默认 "JLCEDA Pro"
// 只读本地工程包、写入客户端离线库；不回写原理图或 PCB。
const uri = __CLI__.args.uri;
const folderPath = __CLI__.args.folderPath;
const fileType = __CLI__.args.fileType || "JLCEDA Pro";

const file = await eda.sys_FileSystem.readFileFromFileSystem(uri);
if (!file) throw new Error("readFileFromFileSystem 返回空，未读到工程包：" + uri);

// Offline Client Local Path：工程进入离线客户端本地库，返回的 uuid 可被 openProject 重新打开。
const saveTo = {
  operation: "Offline Client Local Path",
  folderPath: folderPath,
  fileFormat: "EPRJ3",
};

const proj = await eda.sys_FileManager.importProjectByProjectFile(file, fileType, null, saveTo);
// 同名工程已存在等情况下，EDA 侧可能返回 undefined 而不是抛错；这里显式回传诊断字段。
if (!proj) {
  return { uuid: "", friendlyName: "", note: "importProjectByProjectFile 返回空（疑似同名已存在或被拒）", fileName: file.name, fileSize: file.size };
}
return {
  uuid: proj.uuid,
  friendlyName: proj.friendlyName,
  teamUuid: proj.teamUuid,
  itemType: proj.itemType,
};
