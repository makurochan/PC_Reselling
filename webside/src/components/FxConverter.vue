<template>
  <!-- 日元按「万 + 零头」分两格输，照着「117万1500」的念法填：前一格是万，后一格是万以下的
       日元原数（不乘一千）。零头那格空着就只按万算 -->
  <div class="fx-converter">
    <div class="amt">
      <span class="amt-cur">JPY</span>
      <el-input-number v-model="calcWan" :min="0" :controls="false" inputmode="decimal"
        placeholder="0" class="amt-input" @input="onJpyPart('wan', $event)" />
      <span class="amt-unit">{{ t('fx.unitWan') }}</span>
      <el-input-number v-model="calcRest" :min="0" :precision="0" :controls="false" inputmode="numeric"
        placeholder="0" class="amt-input amt-input--rest" @input="onJpyPart('rest', $event)" />
      <span class="amt-unit">{{ t('fx.unitYen') }}</span>
    </div>
    <div class="amt-total pcr-mono">{{ calcJpy == null ? '' : jpy(calcJpy) }}</div>
    <!-- 两个金额框中间那颗药丸就是换算用的汇率 -->
    <div class="amt-rate">
      <span class="amt-rate-pill pcr-mono">
        <el-icon><Sort /></el-icon>
        {{ RATE_UNIT }} {{ t('currency.JPY_short') }} = <b>{{ rate > 0 ? formatRate(rate) : '—' }}</b> {{ t('currency.CNY_short') }}
      </span>
    </div>
    <div class="amt">
      <span class="amt-cur amt-cur--cny">CNY</span>
      <el-input-number v-model="calcCny" :min="0" :precision="2" :controls="false" inputmode="decimal"
        placeholder="0" class="amt-input" @input="onCny" />
    </div>
  </div>
</template>

<script setup>
// 日元 ⇄ 人民币的双向换算框。汇率页（按今日汇率）和资金池（按出资人的剩余金额汇率）共用：
// 下面那几件事——记住最后改的是哪一边、万与零头的拆合、取整——两边各写一份的话迟早改漂。
// 只做换算，不落库、不参与任何账。口径与全站一致：日元 × rate ÷ RATE_UNIT。
//
// v-model:jpy 是两格合起来的日元总数：外面改它（点速查表、填入「全部剩余」）等于从日元那边输入，
// 里面算出来的也回写给外面（速查表高亮要认它）。
import { ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { Sort } from '@element-plus/icons-vue'
import { RATE_UNIT, formatRate, jpy } from '@/utils/format'

const props = defineProps({
  rate: { type: Number, default: null },
  jpy: { type: Number, default: null }
})
const emit = defineEmits(['update:jpy', 'update:cny'])
const { t } = useI18n()

// 记住最后改的是哪一边：汇率变了时从那一边重算另一边，否则输进去的数会被反算回来、
// 被取整吃掉零头（日元没有小数，人民币两位）。
// 两格都空才算没输；只填了万就按万算，零头空着当 0。
const calcWan = ref(null)
const calcRest = ref(null)
const calcJpy = ref(null)
const calcCny = ref(null)
let calcFrom = 'jpy'

const filled = (v) => v !== null && v !== undefined && v !== '' && !Number.isNaN(Number(v))

// el-input-number 的 @input 在敲字时就触发（v-model 要等失焦），换算要跟着手走
function onJpyPart(part, value) {
  calcFrom = 'jpy'
  if (part === 'wan') calcWan.value = value
  else calcRest.value = value
  calcJpy.value = filled(calcWan.value) || filled(calcRest.value)
    ? Math.round((Number(calcWan.value) || 0) * 10000 + (Number(calcRest.value) || 0)) : null
  recalc()
}

function onCny(value) {
  calcFrom = 'cny'
  calcCny.value = value
  recalc()
}

// 反过来由人民币算出日元时，拆回两格：万取整数，万以下的放进零头。
// 不满一万时万那格留空，与「只填零头」是同一个样子
function splitJpy(value) {
  if (value == null) {
    calcWan.value = calcRest.value = null
    return
  }
  const wan = Math.floor(value / 10000)
  const rest = value - wan * 10000
  calcWan.value = wan || !rest ? wan : null
  calcRest.value = rest || null
}

function recalc() {
  const rate = Number(props.rate)
  if (calcFrom === 'jpy') {
    calcCny.value = filled(calcJpy.value) && rate > 0
      ? Math.round(Number(calcJpy.value) * rate / RATE_UNIT * 100) / 100 : null
  } else {
    calcJpy.value = filled(calcCny.value) && rate > 0
      ? Math.round(Number(calcCny.value) * RATE_UNIT / rate) : null
    splitJpy(calcJpy.value)
  }
  emit('update:jpy', calcJpy.value)
  emit('update:cny', calcCny.value)
}

// 外面给的日元和里面现有的一样就是自己刚回写出去的那个数，不再算一遍
watch(() => props.jpy, (value) => {
  const v = filled(value) ? Math.round(Number(value)) : null
  if (v === calcJpy.value) return
  calcFrom = 'jpy'
  calcJpy.value = v
  splitJpy(v)
  recalc()
}, { immediate: true })

watch(() => props.rate, recalc)
</script>

<style scoped>

/* 计算器：两个金额框是这张卡的主角，做大；汇率与日期收在下面一行 */
.amt {
  display: flex;
  align-items: center;
  border: 1px solid var(--pcr-border);
  border-radius: 8px;
  background: var(--pcr-bg);
  overflow: hidden;
  transition: border-color 0.15s;
}
.amt:focus-within { border-color: var(--pcr-accent); }
.amt-cur {
  flex: none;
  width: 56px;
  align-self: stretch;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 1px;
  color: #f5a623;
  background: rgba(245, 166, 35, 0.08);
  border-right: 1px solid var(--pcr-border);
}
.amt-cur--cny { color: #4ade80; background: rgba(74, 222, 128, 0.08); }
.amt-input { flex: 1 1 auto; width: auto !important; min-width: 0; }
/* 万 / 零头 两格之间一条竖线隔开，单位字跟在各自的数后面 */
.amt-input--rest { border-left: 1px solid var(--pcr-border); }
.amt-unit { flex: none; padding-right: 12px; font-size: 14px; color: var(--pcr-text-dim); }
.amt-input + .amt-unit { margin-left: -8px; }
.amt-total { min-height: 18px; margin-top: 4px; text-align: right; font-size: 12px; color: #f5a623; }
.amt-input :deep(.el-input__wrapper) { box-shadow: none !important; background: transparent; padding: 0 14px; }
.amt-input :deep(.el-input__inner) {
  height: 48px;
  text-align: right;
  font-size: 22px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
  color: var(--pcr-text);
}
/* 两个金额框中间那颗药丸就是换算用的汇率，左右两条细线把它和上下两个框连成一组 */
.amt-rate { display: flex; align-items: center; gap: 10px; padding: 10px 0; }
.amt-rate::before, .amt-rate::after { content: ''; flex: 1 1 auto; height: 1px; background: var(--pcr-border); }
.amt-rate-pill {
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 12px;
  border-radius: 999px;
  font-size: 12px;
  color: var(--pcr-text-dim);
  background: rgba(91, 140, 255, 0.1);
  border: 1px solid rgba(91, 140, 255, 0.28);
}
.amt-rate-pill b { color: var(--pcr-accent); font-size: 14px; font-weight: 600; }
.amt-rate-pill .el-icon { color: var(--pcr-accent); }
</style>
