<template>
	<div>
		<PageHeader
			title="Reconcile with Tally"
			subtitle="What Tally holds, held against what ERPNext sent it."
		>
			<template #actions>
				<Button variant="solid" theme="gray" :loading="running" @click="run"
					>Reconcile</Button
				>
			</template>
		</PageHeader>

		<section class="mb-4 rounded-4 border border-outline-gray-2 p-4">
			<div class="flex flex-wrap items-end gap-3">
				<div class="w-[9.5rem]">
					<FormControl type="date" label="From" v-model="app.fromDate" />
				</div>
				<div class="w-[9.5rem]">
					<FormControl type="date" label="To" v-model="app.toDate" />
				</div>
			</div>
			<p class="mt-2.5 text-p-xs text-ink-gray-5">
				Books: <b class="text-ink-gray-7">{{ app.company || 'no company chosen' }}</b
				>. This reads from Tally and writes nothing to it. Tally has to be open with the
				company loaded.
			</p>
		</section>

		<template v-if="ran">
			<div class="mb-4 grid gap-3 sm:grid-cols-3">
				<div
					v-for="tile in tiles"
					:key="tile.label"
					class="rounded-4 border border-outline-gray-2 p-3"
				>
					<p class="text-p-xs uppercase tracking-wide text-ink-gray-5">
						{{ tile.label }}
					</p>
					<p class="kx-nums mt-1 text-lg-semibold" :class="tile.tone">{{ tile.value }}</p>
					<p class="mt-0.5 text-p-xs text-ink-gray-5">{{ tile.hint }}</p>
				</div>
			</div>

			<section class="mb-6">
				<h2 class="mb-1 text-base-semibold text-ink-gray-8">Ledger balances</h2>
				<p class="mb-2 text-p-sm text-ink-gray-6">
					Each ledger's movement over the period in Tally, against the movement the
					vouchers ERPNext sends carry. A difference is a voucher missing, posted to
					another ledger, rounded differently, or entered in Tally by hand.
				</p>
				<ErrorMessage v-if="balances.error" :message="balances.error" />
				<p
					v-else-if="balances.data && !balances.data.rows.length"
					class="rounded-4 border border-outline-green-3 bg-surface-green-1 p-3 text-p-sm text-ink-green-8"
				>
					All {{ formatNumber(balances.data.matched) }} ledgers moved by exactly what
					ERPNext says.
				</p>
				<div
					v-else-if="balances.data"
					class="overflow-x-auto rounded-4 border border-outline-gray-2"
				>
					<table class="w-full text-p-sm">
						<thead
							class="bg-surface-gray-1 text-left text-p-xs uppercase tracking-wide text-ink-gray-5"
						>
							<tr>
								<th class="px-3 py-2 font-medium">Ledger</th>
								<th class="px-3 py-2 text-right font-medium">ERPNext</th>
								<th class="px-3 py-2 text-right font-medium">Tally</th>
								<th class="px-3 py-2 text-right font-medium">Difference</th>
							</tr>
						</thead>
						<tbody>
							<tr
								v-for="row in balances.data.rows"
								:key="row.ledger"
								class="border-t border-outline-gray-1"
							>
								<td class="px-3 py-1.5 text-ink-gray-8">{{ row.ledger }}</td>
								<td class="kx-nums px-3 py-1.5 text-right text-ink-gray-7">
									{{ drcr(row.erpnext) }}
								</td>
								<td class="kx-nums px-3 py-1.5 text-right text-ink-gray-7">
									{{ row.in_tally ? drcr(row.tally) : 'Not in Tally' }}
								</td>
								<td
									class="kx-nums px-3 py-1.5 text-right font-medium text-ink-red-6"
								>
									{{ row.in_tally ? drcr(row.difference) : '-' }}
								</td>
							</tr>
						</tbody>
					</table>
				</div>
			</section>

			<section class="mb-6">
				<h2 class="mb-1 text-base-semibold text-ink-gray-8">
					Documents missing from Tally
				</h2>
				<p class="mb-2 text-p-sm text-ink-gray-6">
					Documents in the period whose voucher number Tally's Day Book does not hold.
				</p>
				<ErrorMessage v-if="missing.error" :message="missing.error" />
				<template v-else-if="missing.data">
					<p
						v-if="!missing.data.rows.length"
						class="rounded-4 border border-outline-green-3 bg-surface-green-1 p-3 text-p-sm text-ink-green-8"
					>
						All {{ formatNumber(missing.data.sent) }} documents are in Tally.
					</p>
					<DocumentList v-else :rows="missing.data.rows" />
					<p
						v-if="missing.data.auto_numbered_in_tally"
						class="mt-2 text-p-xs text-ink-gray-5"
					>
						{{ formatNumber(missing.data.auto_numbered_in_tally) }} vouchers in Tally
						carry a number Tally assigned itself, so they cannot be matched to a
						document by number and are not counted as missing.
					</p>
				</template>
			</section>

			<section>
				<h2 class="mb-1 text-base-semibold text-ink-gray-8">
					Withdrawn in ERPNext, still in Tally
				</h2>
				<p class="mb-2 text-p-sm text-ink-gray-6">
					Documents cancelled or amended in ERPNext after Tally received them. Cancel or
					alter each one in Tally, where you can see what it affects.
				</p>
				<ErrorMessage v-if="withdrawn.error" :message="withdrawn.error" />
				<template v-else-if="withdrawn.data">
					<p
						v-if="!withdrawn.data.rows.length"
						class="rounded-4 border border-outline-green-3 bg-surface-green-1 p-3 text-p-sm text-ink-green-8"
					>
						Nothing Tally holds has been withdrawn in ERPNext.
					</p>
					<DocumentList v-else :rows="withdrawn.data.rows" with-reason />
				</template>
			</section>

			<section class="mt-6">
				<h2 class="mb-1 text-base-semibold text-ink-gray-8">Stock</h2>
				<p class="mb-2 text-p-sm text-ink-gray-6">
					Each stock item's quantity at the end of {{ app.toDate || 'today' }}, in Tally
					against ERPNext, across every warehouse. A difference is a movement Tally has
					not been sent, or stock moved in Tally by hand. Values are compared by size.
				</p>
				<ErrorMessage v-if="stock.error" :message="stock.error" />
				<p
					v-else-if="stock.data && !stock.data.rows.length"
					class="rounded-4 border border-outline-green-3 bg-surface-green-1 p-3 text-p-sm text-ink-green-8"
				>
					All {{ formatNumber(stock.data.matched) }} items hold the same quantity in both.
				</p>
				<div
					v-else-if="stock.data"
					class="overflow-x-auto rounded-4 border border-outline-gray-2"
				>
					<table class="w-full text-p-sm">
						<thead
							class="bg-surface-gray-1 text-left text-p-xs uppercase tracking-wide text-ink-gray-5"
						>
							<tr>
								<th class="px-3 py-2 font-medium">Item</th>
								<th class="px-3 py-2 text-right font-medium">ERPNext</th>
								<th class="px-3 py-2 text-right font-medium">Tally</th>
								<th class="px-3 py-2 text-right font-medium">Difference</th>
							</tr>
						</thead>
						<tbody>
							<tr
								v-for="row in stock.data.rows"
								:key="row.item"
								class="border-t border-outline-gray-1"
							>
								<td class="px-3 py-1.5 text-ink-gray-8">{{ row.item }}</td>
								<td class="kx-nums px-3 py-1.5 text-right text-ink-gray-7">
									{{ quantity(row.erpnext_quantity) }}
								</td>
								<td class="kx-nums px-3 py-1.5 text-right text-ink-gray-7">
									{{
										row.in_tally ? quantity(row.tally_quantity) : 'Not in Tally'
									}}
								</td>
								<td
									class="kx-nums px-3 py-1.5 text-right font-medium text-ink-red-6"
								>
									{{ row.in_tally ? quantity(row.quantity_difference) : '-' }}
								</td>
							</tr>
						</tbody>
					</table>
				</div>
			</section>
		</template>

		<EmptyState
			v-else-if="!running"
			title="Nothing reconciled yet"
			description="Reconcile reads Tally's ledger balances and Day Book for the period and holds them against ERPNext's own figures. It writes nothing."
		>
			<template #action>
				<Button variant="solid" theme="gray" :loading="running" @click="run"
					>Reconcile</Button
				>
			</template>
		</EmptyState>
	</div>
</template>

<script setup lang="ts">
import { computed, defineComponent, h, reactive, ref } from 'vue'
import { Button, ErrorMessage, FormControl } from 'frappe-ui'

import EmptyState from '@/components/EmptyState.vue'
import PageHeader from '@/components/PageHeader.vue'
import { api, errorMessage, formatNumber } from '@/api'
import { appStore } from '@/stores/app'

const app = appStore.state

type Part = { data: any; error: string }
const balances = reactive<Part>({ data: null, error: '' })
const missing = reactive<Part>({ data: null, error: '' })
const withdrawn = reactive<Part>({ data: null, error: '' })
const stock = reactive<Part>({ data: null, error: '' })
const running = ref(false)
const ran = ref(false)

const tiles = computed(() => [
	{
		label: 'Ledgers that differ',
		value: balances.data
			? formatNumber(balances.data.mismatched + balances.data.missing_in_tally)
			: '-',
		hint: balances.data ? `of ${formatNumber(balances.data.ledgers)} touched` : 'not read',
		tone: balances.data?.rows?.length ? 'text-ink-red-6' : 'text-ink-gray-7',
	},
	{
		label: 'Missing from Tally',
		value: missing.data ? formatNumber(missing.data.missing) : '-',
		hint: missing.data ? `of ${formatNumber(missing.data.sent)} documents` : 'not read',
		tone: missing.data?.missing ? 'text-ink-red-6' : 'text-ink-gray-7',
	},
	{
		label: 'Withdrawn, still in Tally',
		value: withdrawn.data ? formatNumber(withdrawn.data.count) : '-',
		hint: 'to settle in Tally',
		tone: withdrawn.data?.count ? 'text-ink-amber-6' : 'text-ink-gray-7',
	},
])

/** An amount the way an accountant reads a ledger: Dr for a debit, Cr for a credit. */
function drcr(value: string | null) {
	const n = Number(value)
	if (!value || Number.isNaN(n)) return '-'
	if (n === 0) return '0.00'
	const text = Math.abs(n).toLocaleString('en-IN', {
		minimumFractionDigits: 2,
		maximumFractionDigits: 2,
	})
	return `${text} ${n < 0 ? 'Dr' : 'Cr'}`
}

/** A quantity with its sign, to three places, the way a stock summary shows one. */
function quantity(value: string | null) {
	const n = Number(value)
	if (value === null || value === undefined || Number.isNaN(n)) return '-'
	return n.toLocaleString('en-IN', { maximumFractionDigits: 3 })
}

async function load(part: Part, method: string, args: any) {
	part.data = null
	part.error = ''
	try {
		const r = await api(method, args)
		if (r && r.success === false) part.error = r.error || 'Tally did not answer.'
		else part.data = r
	} catch (e) {
		part.error = errorMessage(e)
	}
}

async function run() {
	running.value = true
	const args = { company: app.company, from_date: app.fromDate, to_date: app.toDate }
	try {
		await Promise.all([
			load(balances, 'tally_erpnext_connector.api.export.reconcile_balances', args),
			load(missing, 'tally_erpnext_connector.api.export.verify_in_tally', args),
			load(withdrawn, 'tally_erpnext_connector.api.export.stale_in_tally', {
				company: app.company,
			}),
			load(stock, 'tally_erpnext_connector.api.export.reconcile_stock', {
				company: app.company,
				to_date: app.toDate,
			}),
		])
		ran.value = true
	} finally {
		running.value = false
	}
}

/** One list for both document sections, so they cannot come to read differently. */
const DocumentList = defineComponent({
	props: { rows: { type: Array as () => any[], required: true }, withReason: Boolean },
	setup(props) {
		return () =>
			h('div', { class: 'overflow-x-auto rounded-4 border border-outline-gray-2' }, [
				h('table', { class: 'w-full text-p-sm' }, [
					h(
						'thead',
						{
							class: 'bg-surface-gray-1 text-left text-p-xs uppercase tracking-wide text-ink-gray-5',
						},
						h('tr', [
							h('th', { class: 'px-3 py-2 font-medium' }, 'Document'),
							h('th', { class: 'px-3 py-2 font-medium' }, 'Voucher'),
							h(
								'th',
								{ class: 'px-3 py-2 font-medium' },
								props.withReason ? 'What changed' : 'Date'
							),
						])
					),
					h(
						'tbody',
						props.rows.map((row: any) =>
							h(
								'tr',
								{ key: row.document, class: 'border-t border-outline-gray-1' },
								[
									h(
										'td',
										{
											class: 'px-3 py-1.5 font-mono text-p-xs text-ink-gray-8',
										},
										row.document
									),
									h(
										'td',
										{ class: 'px-3 py-1.5 text-ink-gray-7' },
										`${row.kind || row.voucher_type || ''} ${
											row.voucher_number || ''
										}`.trim()
									),
									h(
										'td',
										{ class: 'px-3 py-1.5 text-ink-gray-6' },
										props.withReason ? row.reason || '' : row.date || ''
									),
								]
							)
						)
					),
				]),
			])
	},
})
</script>
