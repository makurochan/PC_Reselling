import { defineStore } from 'pinia'
import { ref } from 'vue'
import { optionsApi } from '@/api'

// 枚举、品牌、型号、购买平台这类基础字典全站共用一份，避免每个页面各自拉一遍。
export const useMetaStore = defineStore('meta', () => {
  const enums = ref({ statuses: [], media_categories: [], device_part_types: [], catalog_categories: [], currencies: [] })
  // 品牌与型号都按部件类型分（category：gpu / cpu / ram …，单卡算 gpu），一次全拉回来，
  // 用的地方经 brandsOf / modelsOf 按类型取。录入一律只能从这里选，在「品牌型号」页维护
  const brands = ref([])
  // 购买平台以前是后端写死的枚举，现在是用户自己维护的字典表（系统配置里可增删）
  const platforms = ref([])
  // 型号不分品牌，带预计售价（人民币、单件）：显卡详情页的「型号」下拉和整机部件里
  // 显卡那一行用的是同一份候选，各自拉一遍只会拉出两份不同步的清单
  const models = ref([])
  // 规格字典（目前只有内存的单条容量）与型号 × 规格的价表 [{ model_id, spec_id, expected_price }]。
  // 这些类型（enums.spec_priced_categories）的价由两样一起定，型号自己的 expected_price 不读
  const specs = ref([])
  const specPrices = ref([])
  // 归属人 / 出资人：就是用户系统里的账号，[{ id, name, username, is_active }]。
  // 货和钱上存的是 id，页面显示的名字从这里查；停用的人也在里面——历史货上的归属人
  // 要靠它显示名字，只是下拉里不再列出（见 OwnerSelect）。加人、改名在「系统配置 → 用户」
  const people = ref([])
  const loaded = ref(false)

  async function ensure() {
    if (loaded.value) return
    await reload()
  }

  async function reload() {
    const [e, b, m, p, u, s, sp] = await Promise.all([
      optionsApi.enums(), optionsApi.brands(), optionsApi.models(), optionsApi.platforms(),
      optionsApi.people(), optionsApi.specs(), optionsApi.specPrices()
    ])
    enums.value = e
    brands.value = b.items || []
    models.value = m.items || []
    specs.value = s.items || []
    specPrices.value = sp.items || []
    platforms.value = p.items || []
    people.value = u.items || []
    loaded.value = true
  }

  async function reloadBrands() {
    const b = await optionsApi.brands()
    brands.value = b.items || []
  }

  async function reloadModels() {
    const m = await optionsApi.models()
    models.value = m.items || []
  }

  // 删型号 / 删规格会连带删掉价表里那一行或一列（外键级联），所以价表一起重拉
  async function reloadSpecs() {
    const [s, sp] = await Promise.all([optionsApi.specs(), optionsApi.specPrices()])
    specs.value = s.items || []
    specPrices.value = sp.items || []
  }

  async function reloadPlatforms() {
    const p = await optionsApi.platforms()
    platforms.value = p.items || []
  }

  // 用户管理里加人、改名、停用之后调它，各处下拉和显示的名字才跟着变
  async function reloadPeople() {
    const u = await optionsApi.people()
    people.value = u.items || []
  }

  function brandsOf(category) {
    return brands.value.filter((b) => b.category === category)
  }
  function modelsOf(category) {
    return models.value.filter((m) => m.category === category)
  }
  // 录入下拉的候选：只列「可选」的，「置顶」的排最前（两个开关在「品牌型号」页拨，后端
  // options_api._MODEL_COLUMNS）。current 是这件货上已经录着的型号：它被关成不可选之后也得
  // 留在候选里，否则下拉里认不出当前值，看着像被清空了
  function pickableModelsOf(category, current) {
    const key = (v) => String(v ?? '').trim().toLowerCase()
    const list = modelsOf(category).filter((m) => m.is_selectable !== false || (current && key(m.name) === key(current)))
    return [...list.filter((m) => m.is_pinned), ...list.filter((m) => !m.is_pinned)]
  }

  function specsOf(category) {
    return specs.value.filter((x) => x.category === category)
  }
  function isSpecPriced(category) {
    return (enums.value.spec_priced_categories || []).includes(category)
  }

  // 按名字查单件预计售价，口径与后端 catalog.lookup 一致：名字按小写比；按规格定价的
  // 类型要型号和规格都对上，否则只看型号。查不到给 null
  function expectedPriceOf(category, modelName, specName) {
    const key = (v) => String(v ?? '').trim().toLowerCase()
    if (!key(modelName)) return null
    const model = modelsOf(category).find((m) => key(m.name) === key(modelName))
    if (!model) return null
    if (!isSpecPriced(category)) return model.expected_price ?? null
    const spec = specsOf(category).find((x) => key(x.name) === key(specName))
    if (!spec) return null
    return specPrices.value.find((x) => x.model_id === model.id && x.spec_id === spec.id)?.expected_price ?? null
  }

  // id → 显示名。查询串里带回来的是字符串，按数字比；查不到（刚被删、还没刷新）就原样显示
  function personName(id) {
    if (id === null || id === undefined || id === '') return ''
    const hit = people.value.find((x) => x.id === Number(id))
    return hit ? hit.name : String(id)
  }

  return {
    enums, brands, models, specs, specPrices, platforms, people, loaded,
    ensure, reload, reloadBrands, reloadModels, reloadSpecs, reloadPlatforms, reloadPeople, personName,
    brandsOf, modelsOf, pickableModelsOf, specsOf, isSpecPriced, expectedPriceOf
  }
})
