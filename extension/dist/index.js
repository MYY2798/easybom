/**
 * EasyBOM 扩展入口（手写 IIFE，不依赖 npm 构建）。
 *
 * 与官方 SDK 模板等价：SDK 用 esbuild 把 src/index.ts 打成 IIFE、挂到全局
 * `edaEsbuildExportName`，再由 extension.json 的 headerMenus[].registerFn 按名字调用。
 * 这里直接产出同样的形态，好处是别人 clone 仓库后不需要 npm install 就能打包。
 *
 * 扩展只做一件事：把审计窗口弹出来（iframe 加载包内页面）。
 *
 * 为什么不在这里读 BOM、也不在这里调本地服务：
 * 实测 EDA 主进程是 https origin，向 http://127.0.0.1 发 fetch 会被浏览器的私有网络
 * 访问策略拦掉（iframe 内的文档却能正常访问）。因此取 BOM、跑审计、拿下单链接全部由
 * 页面完成——页面里直接调用 parent.eda 的 getBomFile / getComponentsOrderUrl，扩展保持极薄。
 */
var edaEsbuildExportName = (function () {
	'use strict';

	var FRAME_ID = 'easybom_audit';

	/** 打开审计窗口。页面文件在扩展包内，安装时已存入 IndexedDB。 */
	function openFrame() {
		return eda.sys_IFrame.openIFrame('/iframe/index.html', 1180, 840, FRAME_ID, {
			title: 'EasyBOM · BOM 审计台',
			minimizeButton: true,
			maximizeButton: true,
			grayscaleMask: false,
		});
	}

	/** 菜单入口：「高级 → EasyBOM → BOM 审计…」。 */
	async function auditBom() {
		try {
			var opened = await openFrame();
			if (!opened) {
				eda.sys_Dialog.showInformationMessage('审计页面没能打开，请再点一次菜单。', 'EasyBOM');
			}
		}
		catch (err) {
			eda.sys_Dialog.showInformationMessage(
				'审计页面没能打开：' + String(err && err.message ? err.message : err),
				'EasyBOM'
			);
		}
	}

	/** 激活时不做任何事：不联网、不读工程，避免打开就产生副作用。 */
	function activate() {
	}

	return { activate: activate, auditBom: auditBom };
})();