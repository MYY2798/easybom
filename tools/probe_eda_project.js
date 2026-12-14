// EasyBOM EDA CLI 工程探活：读取工程、原理图、图页和器件数量；不修改工程。
const result = {
  projectInfo: null,
  schematics: null,
  pages: null,
  componentIds: null,
  components: null,
  bomFile: null,
};

const safe = async (label, fn) => {
  try {
    return await fn();
  } catch (e) {
    return { error: String(e && e.stack || e) };
  }
};

result.projectInfo = await safe('project', async () => eda.dmt_Project.getCurrentProjectInfo());
result.schematics = await safe('schematics', async () => eda.dmt_Schematic.getAllSchematicsInfo());
result.pages = await safe('pages', async () => eda.dmt_Schematic.getAllSchematicPagesInfo());
result.componentIds = await safe('componentIds', async () => eda.sch_PrimitiveComponent.getAllPrimitiveId());
result.components = await safe('components', async () => eda.sch_PrimitiveComponent.getAll());

try {
  const bom = await eda.sch_ManufactureData.getBomFile('easybom-probe', 'csv');
  result.bomFile = bom ? { name: bom.name, size: bom.size, type: bom.type } : null;
} catch (e) {
  result.bomFile = { error: String(e && e.stack || e) };
}

return result;
