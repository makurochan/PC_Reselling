<template>
  <!-- 包裹的新建 / 编辑弹窗。对账页和包裹列表都从这里打开（open(row, defaults)）。
       没有保存按钮：改动经 useAutoSave 防抖后自动落盘（同显卡 / 整机详情），新建的包裹在第一次
       改动时才 POST 出来，只打开就关掉不会留下空包裹。关闭前 flush 掉没存完的那次，
       这一轮存过的话关掉后发 saved，由页面重拉列表与对账——余额要跟着包裹价值重滚 -->
  <el-dialog v-model="visible" width="720px" :before-close="beforeClose" @closed="onClosed">
    <template #header>
      <div class="dlg-head">
        <span class="dlg-title">{{ form.id ? t('package.edit') : t('package.add') }}</span>
        <AutoSaveBadge :saving="autosave.saving.value" :saved-once="autosave.savedOnce.value" />
        <!-- 还没寄出的包裹在这里寄出：点了填快递单号，填完就算发出（卡推到已寄出、包裹挪进回款对账） -->
        <el-button v-if="!shipped" type="primary" :icon="Van" class="ship-btn" @click="ship">
          {{ t('package.ship') }}
        </el-button>
      </div>
    </template>
    <!-- 版式：上面一块是包裹本身（编号 / 日期 / 买家，寄出后多一行单号），中间是装了哪几张卡——
         一张卡一行、行尾填售价，底栏是价值合计（不能手改，见下），最下面是备注 -->
    <el-form :model="form" label-position="top" class="pkg-form">
      <el-row :gutter="12">
        <el-col :xs="24" :sm="8">
          <!-- 编号不能改：后端建包裹时按年自动编、之后就是这个包裹的身份。
               新建还没落盘时显示的是预览号，灰字 -->
          <el-form-item :label="t('package.packageNo')">
            <div class="no-box pcr-mono" :class="{ 'pcr-dim': !form.id }">{{ packageNo || '—' }}</div>
          </el-form-item>
        </el-col>
        <el-col :xs="12" :sm="8">
          <el-form-item :label="t('package.packDate')">
            <el-date-picker v-model="form.pack_date" type="date" value-format="YYYY-MM-DD" class="full"
              :editable="!isTouch" />
          </el-form-item>
        </el-col>
        <el-col :xs="12" :sm="8">
          <!-- 买家决定这个包裹记在哪本回款账上；只能选，人在「买家」标签页里建 -->
          <el-form-item :label="t('payback.buyer')">
            <el-select v-model="form.buyer_id" clearable class="full" :placeholder="t('payback.noBuyer')"
              :no-data-text="t('payback.buyerEmpty')">
              <el-option v-for="b in buyerOptions" :key="b.id" :label="b.name" :value="b.id" />
            </el-select>
          </el-form-item>
        </el-col>
        <!-- 寄出之后才有这一行，留着是为了改错单号；清空单号就退回「已打包」。
             显不显示看的是 shipped（打开时 / 点寄出时定），不跟着输入走——不然清空重敲时框会消失 -->
        <el-col v-if="shipped" :span="24">
          <el-form-item :label="t('package.trackingNo')">
            <el-input v-model="form.tracking_no" maxlength="64" clearable
              autocapitalize="off" autocorrect="off" spellcheck="false" />
          </el-form-item>
        </el-col>
      </el-row>

      <!-- 显卡面板：标题栏放「添加显卡」，没装卡时中间是一块虚线的空位（点它也能加） -->
      <div class="cards-panel">
        <div class="panel-head">
          <span class="panel-title">{{ t('package.cards') }}</span>
          <span v-if="selectedCards.length" class="pcr-dim head-count">{{ selectedCards.length }}</span>
          <!-- 寄出之后里面装了什么就定了：不能再加、不能再移（后端同样拦着）；清空单号退回已打包才能改 -->
          <el-button v-if="!shipped" class="panel-add" size="small" :icon="Plus" @click="openPicker">{{ t('package.addCard') }}</el-button>
        </div>

        <div v-if="selectedCards.length" class="tile-list">
          <div v-for="c in selectedCards" :key="c.key" class="tile">
            <div class="tile-cover">
              <img v-if="c.cover" :src="thumb(c.cover)" alt="" loading="lazy" />
              <el-icon v-else class="cover-empty"><Picture /></el-icon>
            </div>
            <div class="tile-body">
              <div class="tile-name">{{ cardName(c) || t('card.noModel') }}</div>
              <div class="tile-sub">
                <el-tag v-if="c.kind === 'part'" size="small" effect="plain" class="from-device"
                  :title="c.device_title || ''">{{ t('package.fromDevice') }}</el-tag>
                <span class="pcr-mono pcr-dim">{{ c.mgmt_no }}</span>
                <StatusTag :status="c.status" />
              </div>
            </div>
            <!-- 售价就是货上的售价（人民币），存的时候写回库存；没填时占位显示预计售价 -->
            <div class="tile-price">
              <el-input-number v-model="form.prices[c.key]" :min="0" :precision="2" :controls="false"
                inputmode="decimal" class="price-input" :placeholder="pricePlaceholder(c)"
                @change="fillValue">
                <template #prefix>¥</template>
              </el-input-number>
              <span class="price-kind" :class="form.prices[c.key] != null ? 'is-actual' : 'pcr-dim'">
                {{ form.prices[c.key] != null ? t('package.salePrice') : valueKindText(c) }}
              </span>
            </div>
            <el-button v-if="!shipped" class="tile-remove" text circle :icon="Close" @click="removeCard(c.key)" />
          </div>
        </div>
        <div v-else-if="!shipped" class="tile-empty" @click="openPicker">
          <el-icon><Plus /></el-icon>
          <span>{{ t('package.noCards') }}</span>
        </div>

        <!-- 价值不能直接改：它就是上面各卡售价（没填的按预计售价）的合计，要改就改那一张卡的售价。
             这个数也是回款对账里这个包裹的应收 -->
        <div class="panel-foot">
          <div class="value-hint pcr-dim">
            <span v-if="valueSum.actual">{{ t('package.valueActual') }} {{ cny(valueSum.actual) }}</span>
            <span v-if="valueSum.expected">{{ t('package.valueExpected') }} {{ cny(valueSum.expected) }}</span>
            <span v-if="valueSum.missing" class="value-missing">{{ t('package.valueMissing', { n: valueSum.missing }) }}</span>
          </div>
          <div class="value-total">
            <span class="pcr-dim">{{ t('package.value') }}</span>
            <b class="pcr-mono">{{ cny(form.value_cny) }}</b>
          </div>
        </div>
      </div>

      <el-form-item :label="t('card.note')">
        <el-input v-model="form.note" type="textarea" :rows="2" maxlength="500" />
      </el-form-item>
    </el-form>
  </el-dialog>

  <!-- 选卡窗口：候选同样画成左图右文的横向卡片，点一张就装进包裹并从这里消失，可以连着点几张 -->
  <el-dialog v-model="pickerVisible" :title="t('package.addCard')" width="560px" append-to-body>
    <div v-loading="candidatesLoading" class="tile-list picker-list">
      <div v-for="c in pickable" :key="c.key" class="tile tile--pick" @click="addCard(c.key)">
        <div class="tile-cover">
          <img v-if="c.cover" :src="thumb(c.cover)" alt="" loading="lazy" />
          <el-icon v-else class="cover-empty"><Picture /></el-icon>
        </div>
        <div class="tile-body">
          <div class="tile-name">{{ cardName(c) || t('card.noModel') }}</div>
          <div class="tile-sub">
            <el-tag v-if="c.kind === 'part'" size="small" effect="plain" class="from-device"
              :title="c.device_title || ''">{{ t('package.fromDevice') }}</el-tag>
            <span class="pcr-mono pcr-dim">{{ c.mgmt_no }}</span>
            <StatusTag :status="c.status" />
          </div>
        </div>
        <div class="tile-value">
          <b class="pcr-mono">{{ cny(c.value) }}</b>
          <span class="pcr-dim sub">{{ valueKindText(c) }}</span>
        </div>
      </div>
      <el-empty v-if="!candidatesLoading && !pickable.length" :description="t('package.noCandidates')" :image-size="60" />
    </div>
    <template #footer>
      <el-button type="primary" @click="pickerVisible = false">{{ t('common.confirm') }}</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessageBox } from 'element-plus'
import { Close, Picture, Plus, Van } from '@element-plus/icons-vue'
import { packagesApi } from '@/api'
import { cny, todayIso } from '@/utils/format'
import StatusTag from '@/components/StatusTag.vue'
import AutoSaveBadge from '@/components/AutoSaveBadge.vue'
import { useAutoSave } from '@/composables/useAutoSave'
import { useIsTouch } from '@/composables/useIsMobile'
import { cardName, cardsValue, plain } from './money'

const props = defineProps({
  // 全部买家（含停用的），下拉只列启用的与当前选中的那个
  buyers: { type: Array, default: () => [] }
})
const emit = defineEmits(['saved'])
const { t } = useI18n()
const { isTouch } = useIsTouch()

const visible = ref(false)
// 这次打开之后存成功过没有：有才在关闭时通知页面重拉
let changed = false
// 打包编号只显示、不提交（后端自己编），所以不放进 form——放进去会被当成一次编辑触发保存
const packageNo = ref('')
// keys 是装进来的卡，单卡和整机里的显卡部件混在一起，形如 card-12 / part-5（两张表的 id 会撞号）；
// 保存时再拆回 card_ids / part_ids，所以重新打开后是单卡在前、整机显卡在后
// prices 是每张卡的售价（人民币），按 key 存；就是货上的售价，存包裹时写回库存（见后端 _price_changes）
const form = reactive({ id: null, buyer_id: null, tracking_no: '', pack_date: null, value_cny: null, keys: [], prices: {}, note: '' })
// 正在编辑的包裹里已经装着的卡。候选默认滤掉已打款的卡，它们得并回来，
// 不然卡片上画不出来。每次存完换成响应里的那份：包裹会推进卡的状态，标签要跟着变
const currentCards = ref([])
// 寄出了没有：决定标题栏放「寄出」按钮还是表单里摆单号框，见模板里的说明
const shipped = ref(false)

const buyerOptions = computed(() => props.buyers.filter((b) => b.is_active || b.id === form.buyer_id))

const candidates = ref([])
const candidatesLoading = ref(false)
const pickerVisible = ref(false)

const valueKindText = (c) => (c.value == null ? t('package.valueNone')
  : t(c.value_kind === 'actual' ? 'package.valueActual' : 'package.valueExpected'))
// 图床按 w 参数出缩略图，卡片上的缩略图 72px 宽，取两倍给高分屏
const thumb = (url) => url + (url.includes('?') ? '&' : '?') + 'w=160'
// 售价框的初值：已经有售价的就是它，没有的留空、占位显示预计售价
const initialPrice = (c) => (c.value_kind === 'actual' ? c.value : null)
// 不带货币符号：框前面已经有一个 ¥ 了
const pricePlaceholder = (c) => (c.value_kind === 'expected' ? plain(c.value) : '—')

// 包裹里的卡压过候选：候选只在打开选卡窗口时拉一次，状态可能已经被这个包裹推过了
const known = computed(() => {
  const map = new Map(candidates.value.map((c) => [c.key, c]))
  for (const c of currentCards.value) map.set(c.key, c)
  return map
})
const selectedCards = computed(() => form.keys.map((k) => known.value.get(k)).filter(Boolean))
// 下拉里只列还没装进来的
const pickable = computed(() => candidates.value.filter((c) => !form.keys.includes(c.key)))

// 每次打开都重拉候选：弹窗开着的这段时间里，别的包裹可能刚装走了几张
function openPicker() {
  pickerVisible.value = true
  loadCandidates()
}

// 加卡 / 移卡都跟着重算价值：价值框就是为「装了什么」服务的
function addCard(key) {
  if (key && !form.keys.includes(key)) {
    form.keys.push(key)
    form.prices[key] = initialPrice(known.value.get(key) || {})
  }
  fillValue()
}
function removeCard(key) {
  form.keys = form.keys.filter((x) => x !== key)
  delete form.prices[key]
  fillValue()
}
const idsOf = (kind) => form.keys.filter((k) => k.startsWith(kind + '-')).map((k) => Number(k.slice(kind.length + 1)))

// 一张卡算进合计的价值：框里填了就用框里的；没填的用后端给的参考价值（预计售价，
// 或者框被清空了但货上仍有的售价——清空不会抹掉货上的售价）
function itemValue(c) {
  const price = form.prices[c.key]
  return price != null ? { value: price, value_kind: 'actual' } : c
}

// 已选的卡按实际 / 预计分开合计。查不到价值的卡不当 0 悄悄算进去，单独报出张数
const valueSum = computed(() => {
  const sum = { actual: 0, expected: 0, missing: 0, count: selectedCards.value.length }
  for (const c of selectedCards.value.map(itemValue)) {
    if (c.value == null) sum.missing += 1
    else sum[c.value_kind] += c.value
  }
  return sum
})

function fillValue() {
  form.value_cny = cardsValue(selectedCards.value.map(itemValue))
}

// 已经装进别的包裹的卡后端不给；带上 package_id，正在编辑的这个包裹里的卡不算「别的」
async function loadCandidates() {
  candidatesLoading.value = true
  try {
    candidates.value = (await packagesApi.candidates(form.id ? { package_id: form.id } : {})).items || []
  } finally {
    candidatesLoading.value = false
  }
}

async function doSave() {
  const payload = {
    buyer_id: form.buyer_id || null,
    tracking_no: form.tracking_no,
    pack_date: form.pack_date,
    value_cny: form.value_cny ?? null,
    card_ids: idsOf('card'),
    part_ids: idsOf('part'),
    prices: Object.fromEntries(form.keys.filter((k) => form.prices[k] != null).map((k) => [k, form.prices[k]])),
    note: form.note
  }
  const row = form.id ? await packagesApi.update(form.id, payload) : await packagesApi.create(payload)
  changed = true
  packageNo.value = row.package_no
  // 只刷新卡片上的展示（状态、参考价值），不回灌表单：往返途中敲进售价框的数会被盖掉
  currentCards.value = row.cards || []
  // 新建的回填 id（之后走 PUT）。不是用户编辑，别反过来再触发一轮
  if (form.id !== row.id) {
    await autosave.silently(() => { form.id = row.id })
  }
}

const autosave = useAutoSave(doSave)
watch(form, autosave.schedule, { deep: true })

// 寄出：先要快递单号，填了才算。取消就什么都不改
async function ship() {
  let value
  try {
    ({ value } = await ElMessageBox.prompt(t('package.shipPrompt'), t('package.ship'), {
      confirmButtonText: t('package.ship'),
      cancelButtonText: t('common.cancel'),
      inputValidator: (v) => Boolean(v && v.trim()) || t('package.trackingRequired')
    }))
  } catch {
    return
  }
  form.tracking_no = value.trim()
  shipped.value = true
  // 寄出不等防抖、马上存：存完响应里的卡就是已寄出，标签当场变过来。
  // 等一拍让 watch 先把这次改动登记进 autosave，flush 才有东西可存
  await nextTick()
  await autosave.flush()
}

// 关弹窗（右上角、遮罩、Esc 都走这里）先把没落盘的改动存完
async function beforeClose(done) {
  await autosave.flush()
  done()
}
function onClosed() {
  autosave.pause()
  if (changed) emit('saved')
}

// defaults 只给新建用：从对账页某个买家的账上点「新建包裹」时预选那个买家
async function open(row = null, defaults = {}) {
  autosave.pause()
  autosave.savedOnce.value = false
  changed = false
  // 新建时显示下一个编号，只是预览；真正的编号在第一次落盘那一刻由后端定
  packageNo.value = row?.package_no ?? ''
  if (!row) {
    try {
      packageNo.value = (await packagesApi.nextNo()).package_no
    } catch { /* 拿不到就先空着，存完换成后端编的号 */ }
  }
  Object.assign(form, {
    id: row?.id ?? null,
    buyer_id: row ? (row.buyer_id ?? null) : (defaults.buyer_id ?? null),
    tracking_no: row?.tracking_no ?? '',
    pack_date: row?.pack_date ?? todayIso(),
    value_cny: row?.value_cny ?? null,
    keys: (row?.cards || []).map((c) => c.key),
    prices: Object.fromEntries((row?.cards || []).map((c) => [c.key, initialPrice(c)])),
    note: row?.note ?? ''
  })
  currentCards.value = row?.cards || []
  shipped.value = Boolean(row?.tracking_no)
  // 价值一律是各卡合计。以前手改过的、或者没存价值的老包裹，打开时先按卡算好（只是显示，
  // 下一次改动时随之落盘）；放在 begin() 之前，这一下本身不触发保存
  if (row) fillValue()
  visible.value = true
  loadCandidates()
  await autosave.begin()
}

defineExpose({ open })
</script>

<style scoped>
.sub { font-size: 11px; }
.full { width: 100% !important; }
.ship-btn { margin-left: auto; }
/* 只读的打包编号：和旁边的输入框一样高，但没有输入框的边，看得出不能改 */
.no-box { width: 100%; height: 32px; line-height: 32px; padding: 0 2px; color: #e6edf7; font-size: 15px; }
.dlg-head { display: flex; align-items: center; gap: 12px; padding-right: 24px; }
.dlg-title { font-size: 18px; color: var(--el-text-color-primary); }
.head-count { font-size: 12px; font-weight: 400; }
.pkg-form :deep(.el-form-item) { margin-bottom: 14px; }

/* 显卡面板：一块带标题栏、底栏的卡片，卡片列表在中间 */
.cards-panel {
  border: 1px solid var(--pcr-border);
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.015);
  margin-bottom: 14px;
  overflow: hidden;
}
.panel-head { display: flex; align-items: center; gap: 8px; padding: 8px 10px 8px 14px; border-bottom: 1px solid var(--pcr-border); }
.panel-title { color: var(--el-text-color-primary); font-size: 14px; font-weight: 500; }
.panel-add { margin-left: auto; }
.panel-foot {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 16px;
  padding: 10px 14px;
  border-top: 1px solid var(--pcr-border);
  background: rgba(91, 140, 255, 0.04);
}
.value-total { margin-left: auto; display: flex; align-items: baseline; gap: 10px; font-size: 13px; }
.value-total b { color: #e6edf7; font-size: 20px; font-weight: 600; }

/* 已装的卡：一张一行（左缩略图、中间名称编号状态、右边售价），样子照库存列表手机端的卡片 */
.tile-list { display: flex; flex-direction: column; gap: 8px; width: 100%; padding: 10px; }
.tile {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 8px 6px 8px 8px;
  border: 1px solid var(--pcr-border);
  border-radius: 8px;
  background: var(--pcr-card);
  min-width: 0;
  line-height: 1.5;
}
.tile-cover {
  flex: none;
  width: 64px;
  height: 48px;
  border-radius: 6px;
  overflow: hidden;
  background: #0e1830;
  display: flex;
  align-items: center;
  justify-content: center;
}
.tile-cover img { width: 100%; height: 100%; object-fit: cover; }
.cover-empty { color: #3a4a66; font-size: 20px; }
.tile-body { flex: 1 1 auto; min-width: 0; }
.tile-name { color: #e6edf7; font-size: 14px; font-weight: 500; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tile-sub { display: flex; align-items: center; gap: 8px; margin-top: 2px; font-size: 12px; }
.tile-value { flex: none; display: flex; flex-direction: column; align-items: flex-end; }
.tile-value b { color: #e6edf7; font-size: 14px; font-weight: 600; }
.tile-price { flex: none; display: flex; flex-direction: column; align-items: flex-end; gap: 2px; }
.price-input { width: 140px !important; }
.price-input :deep(input) { text-align: right; }
.price-kind { font-size: 11px; }
.price-kind.is-actual { color: var(--pcr-accent); }
.tile-remove { flex: none; margin-left: 0; }
.from-device { flex: none; }
/* 没装卡时的空位：虚线框，整块可点 */
.tile-empty {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  margin: 10px;
  padding: 18px 0;
  border: 1px dashed var(--pcr-border);
  border-radius: 8px;
  color: var(--pcr-text-dim);
  cursor: pointer;
  transition: border-color .15s, background .15s;
}
.tile-empty:hover { border-color: rgba(91, 140, 255, 0.6); background: rgba(91, 140, 255, 0.05); }
/* 选卡窗口里的候选：整张可点 */
.picker-list { padding: 0; max-height: 60vh; overflow-y: auto; min-height: 80px; }
.tile--pick { cursor: pointer; transition: border-color .15s, background .15s; }
.tile--pick:hover { border-color: rgba(91, 140, 255, 0.6); background: rgba(91, 140, 255, 0.05); }
.tile--pick:active { background: rgba(91, 140, 255, 0.1); }

.value-hint { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 12px; font-size: 12px; line-height: 1.6; }
.value-missing { color: #e6a23c; }

@media (max-width: 768px) {
  .tile { flex-wrap: wrap; gap: 8px; }
  .tile-cover { width: 56px; height: 42px; }
  /* 手机上售价换到下一行占满，不跟名称抢宽度 */
  .tile-price { order: 3; flex: 1 0 100%; flex-direction: row; align-items: center; justify-content: flex-end; gap: 8px; }
  .price-input { width: 150px !important; }
}
/* 移除按钮在触屏上放大一点 */
@media (hover: none) {
  .tile-remove.el-button { width: 36px; height: 36px; }
}
</style>
