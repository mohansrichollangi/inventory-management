<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
    </div>

    <div v-if="initializing" class="loading">{{ t('common.loading') }}</div>
    <div v-else-if="error && !recommendation" class="error">{{ error }}</div>
    <div v-else>
      <div class="card budget-card">
        <div class="budget-header">
          <label for="budget-slider" class="budget-label">{{ t('restocking.budgetSlider') }}</label>
          <span class="budget-value">{{ money(budget) }}</span>
        </div>
        <input
          id="budget-slider"
          v-model.number="budget"
          type="range"
          min="0"
          :max="maxBudget"
          step="500"
          class="budget-slider"
        />
        <div class="budget-range">
          <span>{{ money(0) }}</span>
          <span>{{ money(maxBudget) }}</span>
        </div>
      </div>

      <div class="stats-grid">
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.budget') }}</div>
          <div class="stat-value">{{ money(budget) }}</div>
        </div>
        <div class="stat-card warning">
          <div class="stat-label">{{ t('restocking.spent') }}</div>
          <div class="stat-value">{{ money(totalCost) }}</div>
        </div>
        <div class="stat-card success">
          <div class="stat-label">{{ t('restocking.remaining') }}</div>
          <div class="stat-value">{{ money(remainingBudget) }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">{{ t('restocking.leadTime') }}</div>
          <div class="stat-value">{{ t('restocking.days', { count: leadTimeDays }) }}</div>
        </div>
      </div>

      <div v-if="successMessage" class="notice notice-success" role="status">{{ successMessage }}</div>
      <div v-if="error" class="notice notice-error" role="alert">{{ error }}</div>

      <div class="card">
        <div class="card-header header-row">
          <h3 class="card-title">{{ t('restocking.recommendedItems') }} ({{ items.length }})</h3>
          <button
            type="button"
            class="place-order-btn"
            :disabled="items.length === 0 || submitting || fetching"
            @click="placeOrder"
          >
            {{ submitting ? t('restocking.submitting') : t('restocking.placeOrder') }}
          </button>
        </div>

        <div v-if="items.length === 0" class="empty-state">{{ t('restocking.empty') }}</div>
        <div v-else class="table-container">
          <table>
            <thead>
              <tr>
                <th>{{ t('restocking.table.sku') }}</th>
                <th>{{ t('restocking.table.name') }}</th>
                <th>{{ t('restocking.table.quantity') }}</th>
                <th>{{ t('restocking.table.unitCost') }}</th>
                <th>{{ t('restocking.table.lineTotal') }}</th>
                <th>{{ t('restocking.table.leadTime') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in items" :key="item.sku">
                <td><strong>{{ item.sku }}</strong></td>
                <td>{{ translateProductName(item.name) }}</td>
                <td>{{ item.quantity.toLocaleString() }}</td>
                <td>{{ money(item.unit_cost, true) }}</td>
                <td><strong>{{ money(item.line_total, true) }}</strong></td>
                <td>{{ t('restocking.days', { count: item.lead_time_days }) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'
import { formatCurrency, formatCurrencyWithDecimals } from '../utils/currency'

const { t, currentCurrency, currentLocale, translateProductName } = useI18n()

const DEBOUNCE_MS = 250
const SLIDER_ROUNDING = 1000

const budget = ref(0)
const maxBudget = ref(0)
const recommendation = ref(null)
const initializing = ref(true)
const fetching = ref(false)
const submitting = ref(false)
const error = ref(null)
const successMessage = ref(null)

const items = computed(() => recommendation.value?.items ?? [])
const totalCost = computed(() => recommendation.value?.total_cost ?? 0)
const remainingBudget = computed(() => recommendation.value?.remaining_budget ?? budget.value)
const leadTimeDays = computed(() => recommendation.value?.lead_time_days ?? 0)

const money = (amount, decimals = false) =>
  decimals
    ? formatCurrencyWithDecimals(amount, currentCurrency.value, 2)
    : formatCurrency(amount, currentCurrency.value)

const formatDate = (dateString) => {
  const date = new Date(dateString)
  if (isNaN(date.getTime())) return dateString
  return date.toLocaleDateString(currentLocale.value === 'ja' ? 'ja-JP' : 'en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric'
  })
}

// Monotonic counter so a slow, stale response never overwrites a newer one.
let requestId = 0

const loadRecommendations = async () => {
  const id = ++requestId
  fetching.value = true
  try {
    const data = await api.getRestockingRecommendations(budget.value)
    if (id !== requestId) return
    recommendation.value = data
    error.value = null
  } catch (err) {
    if (id !== requestId) return
    error.value = t('restocking.loadFailed')
    console.error('Failed to load recommendations:', err)
  } finally {
    if (id === requestId) fetching.value = false
  }
}

// Fetch the slider maximum once: budget=0 still returns full_restock_cost.
const init = async () => {
  try {
    const data = await api.getRestockingRecommendations(0)
    maxBudget.value = Math.ceil((data.full_restock_cost || 0) / SLIDER_ROUNDING) * SLIDER_ROUNDING
    recommendation.value = data
  } catch (err) {
    error.value = t('restocking.loadFailed')
    console.error('Failed to initialise restocking:', err)
  } finally {
    initializing.value = false
  }
}

let debounceTimer = null
watch(budget, () => {
  successMessage.value = null
  clearTimeout(debounceTimer)
  debounceTimer = setTimeout(loadRecommendations, DEBOUNCE_MS)
})

const placeOrder = async () => {
  if (items.value.length === 0 || submitting.value) return
  submitting.value = true
  error.value = null
  successMessage.value = null
  try {
    const order = await api.createRestockingOrder({
      items: items.value.map(({ sku, quantity }) => ({ sku, quantity })),
      budget: budget.value
    })
    successMessage.value = t('restocking.orderSuccess', {
      orderNumber: order.order_number,
      date: formatDate(order.expected_delivery)
    })
  } catch (err) {
    // Prefer the server's detail message when present.
    error.value = err.response?.data?.detail || t('restocking.orderFailed')
  } finally {
    submitting.value = false
  }
}

onMounted(init)
onBeforeUnmount(() => clearTimeout(debounceTimer))
</script>

<style scoped>
.budget-card {
  padding: 1.5rem;
  margin-bottom: 1.5rem;
}

.budget-header {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: 1rem;
}

.budget-label {
  font-size: 0.875rem;
  font-weight: 500;
  color: #64748b;
}

.budget-value {
  font-size: 1.5rem;
  font-weight: 600;
  color: #0f172a;
}

.budget-slider {
  width: 100%;
  accent-color: #334155;
  cursor: pointer;
}

.budget-range {
  display: flex;
  justify-content: space-between;
  margin-top: 0.5rem;
  font-size: 0.813rem;
  color: #64748b;
}

.header-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.place-order-btn {
  background: #0f172a;
  color: white;
  border: none;
  border-radius: 6px;
  padding: 0.5rem 1.25rem;
  font-size: 0.875rem;
  font-weight: 500;
  cursor: pointer;
  transition: background 0.2s;
}

.place-order-btn:hover:not(:disabled) {
  background: #334155;
}

.place-order-btn:disabled {
  background: #cbd5e1;
  cursor: not-allowed;
}

.notice {
  padding: 0.75rem 1rem;
  border-radius: 8px;
  margin-bottom: 1.5rem;
  font-size: 0.875rem;
  border: 1px solid;
}

.notice-success {
  background: #f0fdf4;
  border-color: #bbf7d0;
  color: #166534;
}

.notice-error {
  background: #fef2f2;
  border-color: #fecaca;
  color: #991b1b;
}

.empty-state {
  padding: 2rem;
  text-align: center;
  color: #64748b;
  font-size: 0.875rem;
}
</style>
