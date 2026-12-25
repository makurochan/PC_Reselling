<template>
  <!-- 整机详情「部件」模块右侧的编辑区：一次只编辑左边列表里选中的那一件。
       只有字段（两列网格），这件的图片在详情右侧的图片侧栏。 -->
  <div class="part-editor">
    <div class="pe-head">
      <PartTypeTag :type="part.part_type" />
      <span class="pe-title" :class="{ 'pcr-dim': blank }">{{ blank ? t('device.blankSlot') : title }}</span>
      <span v-if="net !== null" class="pcr-dim pe-net">
        {{ t('device.netIncome') }} <b class="pcr-mono">{{ cny(net) }}</b>
      </span>
      <!-- 同类只剩这一件时不给删（deletable=false）：一台机器不可能没有 CPU，
           与其删掉再让人从「添加」里加回来，不如根本不摆这个按钮 -->
      <!-- 置换：只有显卡部件能和单卡互换实物。还没落盘（没 id）或已经卖出的不给 -->
      <el-button v-if="swappable" class="pe-swap" size="small" text type="primary" :icon="Switch"
        @click="emit('swap')">
        {{ t('swap.action') }}
      </el-button>
      <el-button v-if="deletable" class="pe-del" size="small" text type="danger" :icon="Delete"
        @click="emit('remove')">
        {{ t('device.removePart') }}
      </el-button>
    </div>

    <el-form label-position="top" size="small" class="pcr-form pd-form" @submit.prevent>
      <!-- 只有显卡的品牌 / 型号取「品牌型号」页的字典、只能选：它跟单卡共用一份候选，按型号
           估价也靠名字对得上。其余部件直接手填——CPU / 硬盘这些五花八门，先去字典里登记一遍
           再回来选，录一台机器要来回跑好几趟 -->
      <template v-if="isGpu">
        <el-form-item :label="t('card.brand')">
          <el-select v-model="part.brand" clearable :no-data-text="t('catalog.emptyHint')">
            <el-option v-for="b in brandOptions" :key="b.id" :label="b.name" :value="b.name" />
          </el-select>
        </el-form-item>
        <el-form-item :label="t('card.model')">
          <el-select v-model="part.model" clearable :no-data-text="t('catalog.emptyHint')">
            <el-option v-for="m in modelOptions" :key="m.id" :label="m.name" :value="m.name">
              <span>{{ m.name }}</span>
              <span v-if="priced && !specPriced && m.expected_price !== null" class="pe-opt-price pcr-mono">{{ cny(m.expected_price) }}</span>
            </el-option>
          </el-select>
        </el-form-item>
      </template>
      <template v-else>
        <el-form-item :label="t('card.brand')">
          <el-input v-model="part.brand" />
        </el-form-item>
        <el-form-item :label="t('card.model')">
          <el-input v-model="part.model" />
        </el-form-item>
      </template>
      <!-- 「规格」这一栏各类型填的不是一回事（核心编号 / 容量 / 功率 / 芯片组），标题跟着类型走。
           内存手填的型号 + 容量与字典里的名字对上（不分大小写）才估得出价 -->
      <el-form-item :label="t(specLabelKey(part.part_type))">
        <el-input v-model="part.spec" />
      </el-form-item>
      <!-- 同款几条内存合成一行记数量（售价是这一行的总价）。别的类型不摆数量，恒为 1 -->
      <el-form-item v-if="isRam" :label="t('device.quantity')">
        <el-input-number v-model="part.quantity" :min="1" :max="RAM_QUANTITY_MAX" :precision="0"
          :controls="false" value-on-clear="min" inputmode="numeric" class="pe-qty" />
      </el-form-item>
      <el-form-item :label="t('card.serialNo')">
        <el-input v-model="part.serial_no" autocapitalize="off" autocorrect="off" spellcheck="false" />
      </el-form-item>
      <el-form-item :label="t('card.saleDate')">
        <el-date-picker v-model="part.sale_date" type="date" value-format="YYYY-MM-DD" :editable="!isTouch" />
      </el-form-item>
      <el-form-item :label="t('card.status')">
        <StatusSelect v-model="part.status" />
      </el-form-item>
      <!-- 空着 = 跟随整机。只有这一件确实归了别人（比如置换进来的那块卡还算单的）才填 -->
      <el-form-item :label="t('owner.label')">
        <OwnerSelect v-model="part.owner_id" :locked="ownerLocked" :locked-owner="lockedOwner"
          :placeholder="deviceOwner ? t('owner.followDeviceOf', { name: deviceOwner }) : t('owner.followDevice')" />
      </el-form-item>
      <el-form-item :label="t('card.saleAmount')">
        <MoneyInput :amount="part.sale_amount" v-model:currency="part.sale_currency"
          @update:amount="setSaleAmount" />
      </el-form-item>
      <el-form-item :label="t('card.domesticShipping')">
        <MoneyInput v-model:amount="part.domestic_shipping_amount"
          v-model:currency="part.domestic_shipping_currency" />
      </el-form-item>
      <!-- 还没处理的这一件按型号预计售价能卖多少（单价 × 数量），整台的预计利润就是拿它们加起来估的 -->
      <div v-if="expectHint" class="pcr-span-2 pd-note pe-hint">{{ expectHint }}</div>
      <!-- 以日元卖掉的部件，售价按出售日汇率回流归属人的资金池（funds.sync_sale_returns） -->
      <div v-if="saleReturnHint" class="pcr-span-2 pd-note pe-hint">{{ saleReturnHint }}</div>
      <el-form-item :label="t('card.note')" class="pcr-span-2">
        <el-input v-model="part.note" type="textarea" :rows="2" resize="none" />
      </el-form-item>
    </el-form>
    <!-- 这一件的图片不在这里，在详情右侧的图片侧栏：选中部件时侧栏换成它的图 -->
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { Delete, Switch } from '@element-plus/icons-vue'
import { DONE_STATUSES, SOLD_STATUSES, cny, todayIso } from '@/utils/format'
import { RAM_QUANTITY_MAX, hasPartContent, partTitle, specLabelKey } from '@/constants/parts'
import { useMetaStore } from '@/stores/meta'
import { useIsTouch } from '@/composables/useIsMobile'
import PartTypeTag from './PartTypeTag.vue'
import MoneyInput from './MoneyInput.vue'
import StatusSelect from './StatusSelect.vue'
import OwnerSelect from './OwnerSelect.vue'

// 这里**直接改 part 上的字段**（v-model="part.brand"）。part 就是详情页 form.parts
// 里的那个对象，改它正是目的：页面的深层 watch 会看到，600ms 后自动落盘。若改成
// 逐字段 emit 回去，十来个字段 × 每个都要一条事件，除了噪音没有任何好处。
const props = defineProps({
  part: { type: Object, required: true },
  // 这个部件折人民币后的净收入，由页面从上次保存的返回值里按 id 取
  net: { type: Number, default: null },
  // 能不能删。同类只剩一件的必有槽位传 false
  deletable: { type: Boolean, default: true },
  // 整机归属人的显示名：部件自己没填时就是他，用作下拉的占位提示
  deviceOwner: { type: String, default: null },
  // 归属人下拉锁不锁、锁住时说归谁：由页面按上次保存的值算好（见 DeviceDetail 的 partOwnerLocked）
  ownerLocked: { type: Boolean, default: false },
  lockedOwner: { type: Number, default: null }
})
const emit = defineEmits(['remove', 'swap'])

const { t } = useI18n()
const meta = useMetaStore()
const { isTouch } = useIsTouch()

const brandOptions = computed(() => meta.brandsOf(props.part.part_type))
const modelOptions = computed(() => meta.pickableModelsOf(props.part.part_type, props.part.model))
// 这一类估不估预计售价（显卡与内存，见后端 schema.PRICED_CATEGORIES）
const priced = computed(() => (meta.enums.priced_categories || []).includes(props.part.part_type))
// 价由型号 × 规格一起定（内存），型号下拉上就不摆单价了——它没有单价
const specPriced = computed(() => meta.isSpecPriced(props.part.part_type))

// 标「未填写」看的是**有没有内容**，不是「要不要提交」——从服务端载入的行即使字段
// 全空也仍然存在（见 constants/parts.js 里两个函数的分工）
const blank = computed(() => !hasPartContent(props.part))
const sold = computed(() => {
  const v = props.part.sale_amount
  return v !== null && v !== undefined && v !== ''
})
// 置换按库里的那一行来换，所以必须已经存过（有 id）；卖掉的在买家手里，换不了
const swappable = computed(() =>
  props.part.part_type === 'gpu' && Boolean(props.part.id) && !sold.value &&
  !SOLD_STATUSES.has(props.part.status)
)
const title = computed(() => partTitle(props.part))

const isGpu = computed(() => props.part.part_type === 'gpu')
const isRam = computed(() => props.part.part_type === 'ram')

// 填了售价、出售日期还空着就补上今天；为什么、以及为什么挂在输入事件上，见显卡详情的同名函数
function setSaleAmount(v) {
  props.part.sale_amount = v
  if (v !== null && v !== undefined && v !== '' && !props.part.sale_date) props.part.sale_date = todayIso()
}
// 这一件的预计售价，直接按字典现算：选完型号（内存再加容量）马上看得到，不用等自动保存
// 回来。查法与后端 catalog.lookup 一致（meta.expectedPriceOf）
const expectHint = computed(() => {
  if (!priced.value || sold.value || DONE_STATUSES.has(props.part.status) || !props.part.model) return ''
  const price = meta.expectedPriceOf(props.part.part_type, props.part.model, props.part.spec)
  if (price === null) return t(specPriced.value ? 'catalog.partNoSpecPrice' : 'catalog.partNoPrice')
  const qty = Number(props.part.quantity) || 1
  return t('catalog.partExpected', { amount: cny(price * qty) })
})
// 日元售价回不回流资金池、回到谁那里。条件与后端 funds._sale_return 一致：日元、有出售
// 日期、有归属人（部件自己的，没填跟随整机）
const saleReturnHint = computed(() => {
  if (props.part.sale_currency !== 'JPY' || !Number(props.part.sale_amount)) return ''
  const owner = props.part.owner_id ? meta.personName(props.part.owner_id) : props.deviceOwner
  if (!owner) return t('card.poolReturnNoOwner')
  if (!props.part.sale_date) return t('card.poolReturnNeedDate')
  return t('card.poolReturnTo', { name: owner })
})
</script>

<style scoped>
.pe-head { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; }
.pe-title { font-size: 15px; color: #e6edf7; font-weight: 500; }
.pe-net { font-size: 12px; }
.pe-opt-price { float: right; margin-left: 16px; color: #8a94a6; font-size: 12px; }
.pe-qty { width: 100%; }
.pe-qty :deep(.el-input__inner) { text-align: left; }
.pe-swap { margin-left: auto; }
.pe-del { margin-left: auto; }
.pe-swap + .pe-del { margin-left: 0; }
/* 回流提示紧贴在售价那一行下面，与下一个字段拉开同样的间距 */
.pe-hint { margin: -6px 0 14px; }
/* 「删除部件」是 small 文字按钮，24px 高——触屏上撑到能按准 */
@media (hover: none) {
  .pe-del, .pe-swap { min-height: 34px; padding: 8px 10px; }
}
</style>
