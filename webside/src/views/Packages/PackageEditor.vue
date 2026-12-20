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
      </div>
    </template>
    <el-form :model="form" label-position="top">
      <el-row :gutter="12">
        <el-col :xs="24" :sm="8">
          <el-form-item :label="t('package.packageNo')">
            <el-input v-model="form.package_no" maxlength="32" :placeholder="t('package.packageNoHint')"
              autocapitalize="off" autocorrect="off" spellcheck="false" />
          </el-form-item>
        </el-col>
        <el-col :xs="24" :sm="8">
          <el-form-item :label="t('package.packDate')">
            <el-date-picker v-model="form.pack_date" type="date" value-format="YYYY-MM-DD" class="full"
              :editable="!isTouch" />
          </el-form-item>
        </el-col>
        <el-col :xs="24" :sm="8">
          <el-form-item :label="t('package.paidBack')">
            <el-button class="full" :type="form.paid_back ? 'success' : 'primary'" :plain="!form.paid_back"
              :icon="form.paid_back ? Check : null" @click="form.paid_back = !form.paid_back">
              {{ form.paid_back ? t('package.paidBackYes') : t('package.paidBack') }}
            </el-button>
          </el-form-item>
        </el-col>
      </el-row>
      <el-row :gutter="12">
        <el-col :xs="24" :sm="8">
          <!-- 买家决定这个包裹记在哪本回款账上；只能选，人在「买家」标签页里建 -->
          <el-form-item :label="t('payback.buyer')">
            <el-select v-model="form.buyer_id" clearable class="full" :placeholder="t('payback.noBuyer')"
              :no-data-text="t('payback.buyerEmpty')">
              <el-option v-for="b in buyerOptions" :key="b.id" :label="b.name" :value="b.id" />
            </el-select>
          </el-form-item>
        </el-col>
        <el-col :xs="24" :sm="16">
          <el-form-item :label="t('package.trackingNo')">
            <el-input v-model="form.tracking_no" maxlength="64" clearable
              autocapitalize="off" autocorrect="off" spellcheck="false" />
          </el-form-item>
        </el-col>
      </el-row>

      <!-- 显卡：已装的卡一张一行（左图右文），在卡片上移除；最下面那张虚线卡片点开选卡窗口 -->
      <el-form-item>
        <template #label>
          {{ t('package.cards') }}<span v-if="selectedCards.length" class="pcr-dim head-count">{{ selectedCards.length }}</span>
        </template>
        <div class="tile-list">
          <div v-for="c in selectedCards" :key="c.id" class="tile">
            <div class="tile-cover">
              <img v-if="c.cover" :src="thumb(c.cover)" alt="" loading="lazy" />
              <el-icon v-else class="cover-empty"><Picture /></el-icon>
            </div>
            <div class="tile-body">
              <div class="tile-name">{{ cardName(c) || t('card.noModel') }}</div>
              <div class="tile-sub">
                <span class="pcr-mono pcr-dim">{{ c.mgmt_no }}</span>
                <StatusTag :status="c.status" />
              </div>
            </div>
            <div class="tile-value">
              <b class="pcr-mono">{{ cny(c.value) }}</b>
              <span class="pcr-dim sub">{{ valueKindText(c) }}</span>
            </div>
            <el-button class="tile-remove" text circle :icon="Close" @click="removeCard(c.id)" />
          </div>
          <div class="tile tile--add" @click="openPicker">
            <div class="tile-cover tile-cover--add"><el-icon><Plus /></el-icon></div>
            <div class="tile-body">
              <div class="tile-name">{{ t('package.addCard') }}</div>
              <div class="tile-sub pcr-dim">{{ selectedCards.length ? '' : t('package.noCards') }}</div>
            </div>
          </div>
        </div>
      </el-form-item>

      <!-- 选卡时自动填入合计，之后可以手改（报关、保价填的往往不是卖价）；改过了想回到合计就点「重新合计」。
           这个数也是回款对账里这个包裹的应收 -->
      <el-form-item :label="t('package.value') + '（' + t('currency.CNY_short') + '）'">
        <el-input-number v-model="form.value_cny" :min="0" :precision="2" :controls="false" inputmode="decimal" class="full" />
        <div v-if="valueSum.count" class="value-hint pcr-dim">
          <span v-if="valueSum.actual">{{ t('package.valueActual') }} {{ cny(valueSum.actual) }}</span>
          <span v-if="valueSum.expected">{{ t('package.valueExpected') }} {{ cny(valueSum.expected) }}</span>
          <span v-if="valueSum.missing" class="value-missing">{{ t('package.valueMissing', { n: valueSum.missing }) }}</span>
          <el-button link type="primary" size="small" @click="fillValue">{{ t('package.valueRecalc') }}</el-button>
        </div>
      </el-form-item>
      <el-form-item :label="t('package.contents')">
        <el-input v-model="form.contents" type="textarea" :rows="2" maxlength="1000"
          :placeholder="t('package.contentsPlaceholder')" />
      </el-form-item>
      <el-form-item :label="t('card.note')">
        <el-input v-model="form.note" type="textarea" :rows="2" maxlength="500" />
      </el-form-item>
    </el-form>
  </el-dialog>

  <!-- 选卡窗口：候选同样画成左图右文的横向卡片，点一张就装进包裹并从这里消失，可以连着点几张 -->
  <el-dialog v-model="pickerVisible" :title="t('package.addCard')" width="560px" append-to-body>
    <div v-loading="candidatesLoading" class="tile-list picker-list">
      <div v-for="c in pickable" :key="c.id" class="tile tile--pick" @click="addCard(c.id)">
        <div class="tile-cover">
          <img v-if="c.cover" :src="thumb(c.cover)" alt="" loading="lazy" />
          <el-icon v-else class="cover-empty"><Picture /></el-icon>
        </div>
        <div class="tile-body">
          <div class="tile-name">{{ cardName(c) || t('card.noModel') }}</div>
          <div class="tile-sub">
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
import { computed, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { Check, Close, Picture, Plus } from '@element-plus/icons-vue'
import { packagesApi } from '@/api'
import { cny, todayIso } from '@/utils/format'
import StatusTag from '@/components/StatusTag.vue'
import AutoSaveBadge from '@/components/AutoSaveBadge.vue'
import { useAutoSave } from '@/composables/useAutoSave'
import { useIsTouch } from '@/composables/useIsMobile'
import { cardName, cardsValue } from './money'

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
// 最后一次存进库里的编号。编辑时把编号框清空、还没敲完新的，不能把空串存上去——
// 后端会当成「留空自动编号」，给这个包裹换一个新号
let savedNo = ''
const form = reactive({ id: null, package_no: '', buyer_id: null, tracking_no: '', pack_date: null, value_cny: null, card_ids: [], contents: '', paid_back: false, note: '' })
// 正在编辑的包裹里已经装着的卡。候选默认滤掉已打款的卡，它们得并回来，
// 不然卡片上画不出来
const currentCards = ref([])

const buyerOptions = computed(() => props.buyers.filter((b) => b.is_active || b.id === form.buyer_id))

const candidates = ref([])
const candidatesLoading = ref(false)
const pickerVisible = ref(false)

const valueKindText = (c) => (c.value == null ? t('package.valueNone')
  : t(c.value_kind === 'actual' ? 'package.valueActual' : 'package.valueExpected'))
// 图床按 w 参数出缩略图，卡片上的缩略图 72px 宽，取两倍给高分屏
const thumb = (url) => url + (url.includes('?') ? '&' : '?') + 'w=160'

const known = computed(() => {
  const map = new Map(currentCards.value.map((c) => [c.id, c]))
  for (const c of candidates.value) map.set(c.id, c)
  return map
})
const selectedCards = computed(() => form.card_ids.map((id) => known.value.get(id)).filter(Boolean))
// 下拉里只列还没装进来的
const pickable = computed(() => candidates.value.filter((c) => !form.card_ids.includes(c.id)))

// 每次打开都重拉候选：弹窗开着的这段时间里，别的包裹可能刚装走了几张
function openPicker() {
  pickerVisible.value = true
  loadCandidates()
}

// 加卡 / 移卡都跟着重算价值：价值框就是为「装了什么」服务的
function addCard(id) {
  if (id != null && !form.card_ids.includes(id)) form.card_ids.push(id)
  fillValue()
}
function removeCard(id) {
  form.card_ids = form.card_ids.filter((x) => x !== id)
  fillValue()
}

// 已选的卡按实际 / 预计分开合计。查不到价值的卡不当 0 悄悄算进去，单独报出张数
const valueSum = computed(() => {
  const sum = { actual: 0, expected: 0, missing: 0, count: selectedCards.value.length }
  for (const c of selectedCards.value) {
    if (c.value == null) sum.missing += 1
    else sum[c.value_kind] += c.value
  }
  return sum
})

function fillValue() {
  form.value_cny = cardsValue(selectedCards.value)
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
    package_no: form.package_no || savedNo,
    buyer_id: form.buyer_id || null,
    tracking_no: form.tracking_no,
    pack_date: form.pack_date,
    value_cny: form.value_cny ?? null,
    card_ids: form.card_ids,
    contents: form.contents,
    paid_back: form.paid_back,
    note: form.note
  }
  const row = form.id ? await packagesApi.update(form.id, payload) : await packagesApi.create(payload)
  changed = true
  savedNo = row.package_no
  // 新建的回填 id（之后走 PUT）；编号框空着的填上后端编的号。都不是用户编辑，别反过来再触发一轮
  if (form.id !== row.id || !form.package_no) {
    await autosave.silently(() => {
      form.id = row.id
      if (!form.package_no) form.package_no = row.package_no
    })
  }
}

const autosave = useAutoSave(doSave)
watch(form, autosave.schedule, { deep: true })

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
  savedNo = row?.package_no ?? ''
  // 新建时预填下一个编号，只是预览；第一次落盘那一刻后端会再确认（清空也行，后端照样编号）。
  // 在 begin() 之前拿到并填好，否则这次预填本身就会建出一个空包裹
  let nextNo = ''
  if (!row) {
    try {
      nextNo = (await packagesApi.nextNo()).package_no
    } catch { /* 拿不到就留空，后端保存时编号 */ }
  }
  Object.assign(form, {
    id: row?.id ?? null,
    package_no: row?.package_no ?? nextNo,
    buyer_id: row ? (row.buyer_id ?? null) : (defaults.buyer_id ?? null),
    tracking_no: row?.tracking_no ?? '',
    pack_date: row?.pack_date ?? todayIso(),
    value_cny: row?.value_cny ?? null,
    card_ids: (row?.cards || []).map((c) => c.id),
    contents: row?.contents ?? '',
    paid_back: row?.paid_back ?? false,
    note: row?.note ?? ''
  })
  currentCards.value = row?.cards || []
  // 价值框出现之前建的包裹没存价值，打开时先按卡合计填上（只是显示，下一次改动时随之落盘）
  if (row && row.value_cny == null) fillValue()
  visible.value = true
  loadCandidates()
  await autosave.begin()
}

defineExpose({ open })
</script>

<style scoped>
.sub { font-size: 11px; }
.full { width: 100% !important; }
.dlg-head { display: flex; align-items: center; gap: 12px; padding-right: 24px; }
.dlg-title { font-size: 18px; color: var(--el-text-color-primary); }
.head-count { font-size: 12px; font-weight: 400; margin-left: 6px; }

/* 已装的卡：一张一行的横向卡片（左缩略图、中间名称编号状态、右边价值），样子照库存列表手机端的卡片 */
.tile-list { display: flex; flex-direction: column; gap: 8px; width: 100%; margin-top: 10px; }
.tile {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 8px 8px 8px 10px;
  border: 1px solid var(--pcr-border);
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.015);
  min-width: 0;
  line-height: 1.5;
}
.tile-cover {
  flex: none;
  width: 72px;
  height: 54px;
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
.tile-remove { flex: none; margin-left: 0; }
/* 最下面那张「添加显卡」：虚线卡片，版式与上面的卡一样（左边图位放加号） */
.tile--add { border-style: dashed; cursor: pointer; color: var(--pcr-text-dim); transition: border-color .15s, background .15s; }
.tile--add:hover { border-color: rgba(91, 140, 255, 0.6); background: rgba(91, 140, 255, 0.05); }
.tile--add .tile-name { color: var(--pcr-text-dim); }
.tile-cover--add { background: rgba(255, 255, 255, 0.03); border: 1px dashed var(--pcr-border); font-size: 20px; }
/* 选卡窗口里的候选：整张可点 */
.picker-list { margin-top: 0; max-height: 60vh; overflow-y: auto; min-height: 80px; }
.tile--pick { cursor: pointer; transition: border-color .15s, background .15s; }
.tile--pick:hover { border-color: rgba(91, 140, 255, 0.6); background: rgba(91, 140, 255, 0.05); }
.tile--pick:active { background: rgba(91, 140, 255, 0.1); }

.value-hint { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 12px; margin-top: 4px; font-size: 12px; line-height: 1.6; }
.value-missing { color: #e6a23c; }

@media (max-width: 768px) {
  .tile { gap: 8px; }
  .tile-cover { width: 56px; height: 42px; }
}
/* 移除按钮在触屏上放大一点 */
@media (hover: none) {
  .tile-remove.el-button { width: 36px; height: 36px; }
}
</style>
