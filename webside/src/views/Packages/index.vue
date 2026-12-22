<template>
  <!-- 包裹回款：对账 / 包裹 / 银行卡 / 买家 四块，el-tabs 只当标签条用，内容按 tab 渲染。
       数据全由这一层持有、各块只排版：包裹、回款、买家、银行卡任何一样改了，对账的余额都得重滚，
       各块各拉各的就会出现「包裹页改了价值、对账页还是旧余额」。两个编辑弹窗也挂在这一层，
       对账流水里点一行和包裹列表里点编辑打开的是同一个 -->
  <div class="packages-page" v-loading="loading">
    <div class="tabs-row">
      <el-tabs v-model="tab" class="pk-tabs pcr-touch-tabs">
        <el-tab-pane v-for="s in SECTIONS" :key="s.name" :name="s.name">
          <template #label>
            <span class="tab-label"><el-icon><component :is="s.icon" /></el-icon>{{ t(s.labelKey) }}</span>
          </template>
        </el-tab-pane>
      </el-tabs>
      <!-- 每个标签页的主操作（新建那一下）都放在标签条最右边，不占页面里的一行；按哪个由 TAB_ACTIONS 决定 -->
      <el-button v-if="tabAction" type="primary" :icon="Plus" class="tab-action" @click="tabAction.run()">
        {{ t(tabAction.labelKey) }}
      </el-button>
    </div>

    <LedgerTab v-if="tab === 'ledger'" v-model:buyer-key="buyerKey" :ledger="ledger"
      @open-package="openPackageById" @open-payback="(e) => paybackEditor.open(e)" />
    <PackagesTab v-else-if="tab === 'packages'" :packages="packages" @open="(row) => packageEditor.open(row)" />
    <BankCardsTab v-else-if="tab === 'bankCards'" ref="bankCardsTab" :items="bankCards" @changed="onBankCardsChanged" />
    <BuyersTab v-else-if="tab === 'buyers'" ref="buyersTab" :items="buyers" :books="ledger.buyers" @changed="onBuyersChanged" />

    <PackageEditor ref="packageEditor" :buyers="buyers" @saved="onPackageSaved" />
    <PaybackEditor ref="paybackEditor" :buyers="buyers" :bank-cards="bankCards" :books="ledger.buyers"
      @saved="onPaybackSaved" />
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { Box, CreditCard, Notebook, Plus, User } from '@element-plus/icons-vue'
import { packagesApi, paybacksApi } from '@/api'
import LedgerTab from './LedgerTab.vue'
import PackagesTab from './PackagesTab.vue'
import BankCardsTab from './BankCardsTab.vue'
import BuyersTab from './BuyersTab.vue'
import PackageEditor from './PackageEditor.vue'
import PaybackEditor from './PaybackEditor.vue'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()

const SECTIONS = [
  { name: 'ledger', labelKey: 'payback.tabLedger', icon: Notebook },
  { name: 'packages', labelKey: 'payback.tabPackages', icon: Box },
  { name: 'bankCards', labelKey: 'payback.tabBankCards', icon: CreditCard },
  { name: 'buyers', labelKey: 'payback.tabBuyers', icon: User }
]
// 在哪一块记在 URL 上，刷新还停在同一块（同系统配置页）
const tab = ref(SECTIONS.some((s) => s.name === route.query.tab) ? route.query.tab : 'ledger')
watch(tab, (v) => router.replace({ query: { ...route.query, tab: v } }))

const loading = ref(false)
const packages = ref([])
const ledger = ref({ buyers: [], entries: [] })
const buyers = ref([])
const bankCards = ref([])
// 对账页只看哪本账（LedgerTab 的 keyOf：买家 id 的字符串 / 'none'，空串 = 全部）。放在这一层，
// 切去别的标签页再回来还停在同一个买家上
const buyerKey = ref('')

const packageEditor = ref(null)
const paybackEditor = ref(null)
// 银行卡 / 买家的编辑弹窗在各自的标签页里，标签条上的「新增」经 ref 调它们暴露出来的 openEditor
const bankCardsTab = ref(null)
const buyersTab = ref(null)

const TAB_ACTIONS = {
  ledger: { labelKey: 'payback.add', run: () => addPayback() },
  packages: { labelKey: 'package.add', run: () => packageEditor.value.open() },
  bankCards: { labelKey: 'bankCard.add', run: () => bankCardsTab.value?.openEditor() },
  buyers: { labelKey: 'buyer.add', run: () => buyersTab.value?.openEditor() }
}
const tabAction = computed(() => TAB_ACTIONS[tab.value])

const loadPackages = async () => { packages.value = (await packagesApi.list()).items || [] }
const loadLedger = async () => { ledger.value = await paybacksApi.ledger() }
const loadBuyers = async () => { buyers.value = (await paybacksApi.buyers()).items || [] }
const loadBankCards = async () => { bankCards.value = (await paybacksApi.bankCards()).items || [] }

async function reload(...loaders) {
  loading.value = true
  try {
    await Promise.all(loaders.map((f) => f()))
  } finally {
    loading.value = false
  }
}

// 记一笔回款：正在只看某个买家的账时预选他（'none' 是未指定买家那本，同样不预选）
function addPayback() {
  const id = buyerKey.value && buyerKey.value !== 'none' ? Number(buyerKey.value) : null
  paybackEditor.value.open(null, { buyer_id: id })
}

// 对账流水里的包裹行只带摘要，弹窗要整行（装了哪些卡），从包裹列表里找
async function openPackageById(id) {
  let row = packages.value.find((p) => p.id === id)
  if (!row) {
    await loadPackages()
    row = packages.value.find((p) => p.id === id)
  }
  if (row) packageEditor.value.open(row)
}

// 包裹的价值、买家变了，余额和买家名下的件数都跟着变
const onPackageSaved = () => reload(loadPackages, loadLedger, loadBuyers)
// 回款进了哪张卡也算在卡的合计里
const onPaybackSaved = () => reload(loadLedger, loadBankCards, loadBuyers)
// 改了卡的开户行 / 户名，流水里显示的卡名要换
const onBankCardsChanged = () => reload(loadBankCards, loadLedger)
// 改名、停用买家，包裹列表上的买家名和对账的买家卡都要换
const onBuyersChanged = () => reload(loadBuyers, loadLedger, loadPackages)

onMounted(() => reload(loadPackages, loadLedger, loadBuyers, loadBankCards))
</script>

<style scoped>
.tabs-row { display: flex; align-items: center; gap: 12px; margin-bottom: 12px; }
.pk-tabs { flex: 1 1 auto; min-width: 0; }
.tab-action { flex: none; }
.pk-tabs :deep(.el-tabs__content) { display: none; }
.pk-tabs :deep(.el-tabs__header) { margin-bottom: 0; }
.pk-tabs :deep(.el-tabs__nav-wrap::after) { background-color: var(--pcr-border); }
.tab-label { display: inline-flex; align-items: center; gap: 6px; }
</style>
