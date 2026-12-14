// 等待工程树数据加载完成；供 CLI 打开工程后读取图页前调用。
const projectPath = __CLI__.args.path;
const ready = await eda.dmt_Project.waitForReady(projectPath, 15000);
return { ready };
