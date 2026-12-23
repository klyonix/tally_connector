<template>
	<div>
		<PageHeader
			title="From Tally"
			subtitle="Vouchers keyed in Tally, brought back for somebody to decide what each becomes in ERPNext."
		>
			<template #actions>
				<Button variant="subtle" :loading="rechecking" @click="recheck">Check again</Button>
				<Button variant="solid" theme="gray" :loading="reading" @click="readTally">
					Read from Tally
				</Button>
			</template>
		</PageHeader>

		<ErrorMessage v-if="error" :message="error" class="mb-4" />

		<section class="mb-4 rounded-4 border border-outline-gray-2 p-4">
			<div class="flex flex-wrap items-end gap-3">
				<div class="w-[11rem]">
					<FormControl type="date" label="Bring vouchers back from" v-model="fromDate" />
				</div>
				<p class="pb-1.5 text-p-sm text-ink-gray-6">
					<template v-if="savedFrom">
						Reading from {{ savedFrom }}. Each read asks Tally only for what changed
						since the last one.
					</template>
					<template v-else>
						Choose a date for the first read. Vouchers dated before it are left alone.
					</template>
				</p>
			</div>
			<p v-if="lastRead" class="mt-2.5 text-p-xs text-ink-gray-5" aria-live="polite">
				{{ lastRead }}
			</p>
		</section>

		<div class="mb-3 inline-flex rounded-4 border border-outline-gray-2 p-0.5" role="tablist">
			<button
				v-for="v in views"
				:key="v.key"
				type="button"
				role="tab"
				:aria-selected="view === v.key"
				class="rounded-3 px-3 py-1 text-p-sm"
				:class="view === v.key ? 'bg-surface-gray-3 text-ink-gray-9' : 'text-ink-gray-6'"
				@click="switchView(v.key)"
			>
				{{ v.label }}
				<span class="kx-nums ml-1 text-ink-gray-5">{{ formatNumber(v.waiting()) }}</span>
			</button>
		</div>

		<div v-if="view === 'vouchers'" class="mb-3 flex flex-wrap gap-1.5" role="tablist">
			<button
				v-for="tab in tabs"
				:key="tab.status"
				type="button"
				role="tab"
				:aria-selected="status === tab.status"
				class="rounded-4 border px-2.5 py-1 text-p-sm transition"
				:class="
					status === tab.status
						? 'border-outline-gray-4 bg-surface-gray-2 text-ink-gray-9'
						: 'border-outline-gray-2 text-ink-gray-6 hover:bg-surface-gray-1'
				"
				@click="choose(tab.status)"
			>
				{{ tab.label }}
				<span class="kx-nums ml-1 text-ink-gray-5">{{
					formatNumber(counts[tab.status] || 0)
				}}</span>
			</button>
		</div>

		<template v-if="view === 'vouchers'">
			<div v-if="rows.length" class="overflow-x-auto rounded-4 border border-outline-gray-2">
				<table class="w-full text-p-sm">
					<thead
						class="bg-surface-gray-1 text-left text-p-xs uppercase tracking-wide text-ink-gray-5"
					>
						<tr>
							<th class="px-3 py-2 font-medium">Date</th>
							<th class="px-3 py-2 font-medium">Voucher</th>
							<th class="px-3 py-2 font-medium">Party</th>
							<th class="px-3 py-2 text-right font-medium">Amount</th>
							<th class="px-3 py-2 font-medium">Status</th>
						</tr>
					</thead>
					<tbody>
						<template v-for="row in rows" :key="row.name">
							<tr
								class="cursor-pointer border-t border-outline-gray-1 hover:bg-surface-gray-1"
								:aria-expanded="open === row.name"
								tabindex="0"
								@click="toggle(row)"
								@keydown.enter="toggle(row)"
							>
								<td class="px-3 py-1.5 text-ink-gray-7">{{ row.voucher_date }}</td>
								<td class="px-3 py-1.5 text-ink-gray-8">
									{{ row.voucher_type }}
									<span class="font-mono text-p-xs text-ink-gray-6">{{
										row.voucher_number
									}}</span>
								</td>
								<td class="px-3 py-1.5 text-ink-gray-7">{{ row.party || '-' }}</td>
								<td class="kx-nums px-3 py-1.5 text-right text-ink-gray-8">
									{{ money(row.amount) }}
								</td>
								<td class="px-3 py-1.5">
									<Badge
										:theme="tone(row.status)"
										variant="subtle"
										:label="row.status"
									/>
									<p
										v-if="row.problems && row.status === 'Waiting'"
										class="mt-0.5 text-p-xs text-ink-red-6"
									>
										{{ row.problems.split('\n')[0] }}
									</p>
								</td>
							</tr>
							<tr
								v-if="open === row.name"
								class="border-t border-outline-gray-1 bg-surface-gray-1"
							>
								<td colspan="5" class="px-3 py-3">
									<div v-if="detail" class="flex flex-col gap-3">
										<p
											v-if="detail.narration"
											class="text-p-sm text-ink-gray-7"
										>
											{{ detail.narration }}
										</p>
										<div
											v-if="detail.items?.length"
											class="overflow-x-auto rounded-4 border border-outline-gray-2 bg-surface-white"
										>
											<table class="w-full text-p-sm">
												<thead
													class="text-left text-p-xs uppercase tracking-wide text-ink-gray-5"
												>
													<tr>
														<th class="px-3 py-1.5 font-medium">
															Stock item in Tally
														</th>
														<th class="px-3 py-1.5 font-medium">
															In ERPNext
														</th>
														<th
															class="px-3 py-1.5 text-right font-medium"
														>
															Quantity
														</th>
														<th
															class="px-3 py-1.5 text-right font-medium"
														>
															Amount
														</th>
													</tr>
												</thead>
												<tbody>
													<tr
														v-for="(item, i) in detail.items"
														:key="i"
														class="border-t border-outline-gray-1"
													>
														<td class="px-3 py-1.5 text-ink-gray-8">
															{{ item.tally_item }}
														</td>
														<td class="px-3 py-1.5 text-ink-gray-7">
															<template v-if="item.item_code">
																{{ item.item_code }}
																<span class="text-ink-gray-5"
																	>· {{ item.account }}</span
																>
															</template>
															<span
																v-else-if="isInvoice(detail.makes)"
																class="text-ink-red-6"
																>Nothing in ERPNext</span
															>
															<span v-else class="text-ink-gray-5"
																>-</span
															>
														</td>
														<td
															class="kx-nums px-3 py-1.5 text-right text-ink-gray-8"
														>
															{{
																formatNumber(
																	Math.abs(Number(item.quantity))
																)
															}}
															{{ item.unit }}
														</td>
														<td
															class="kx-nums px-3 py-1.5 text-right text-ink-gray-8"
														>
															{{
																money(Math.abs(Number(item.amount)))
															}}
														</td>
													</tr>
												</tbody>
											</table>
										</div>
										<div
											class="overflow-x-auto rounded-4 border border-outline-gray-2 bg-surface-white"
										>
											<table class="w-full text-p-sm">
												<thead
													class="text-left text-p-xs uppercase tracking-wide text-ink-gray-5"
												>
													<tr>
														<th class="px-3 py-1.5 font-medium">
															Ledger in Tally
														</th>
														<th class="px-3 py-1.5 font-medium">
															In ERPNext
														</th>
														<th
															class="px-3 py-1.5 text-right font-medium"
														>
															Amount
														</th>
													</tr>
												</thead>
												<tbody>
													<tr
														v-for="(line, i) in detail.lines"
														:key="i"
														class="border-t border-outline-gray-1"
													>
														<td class="px-3 py-1.5 text-ink-gray-8">
															{{ line.ledger }}
														</td>
														<td class="px-3 py-1.5 text-ink-gray-7">
															<template v-if="line.party">
																{{ line.party_type }}
																{{ line.party }}
																<span class="text-ink-gray-5"
																	>· {{ line.account }}</span
																>
															</template>
															<template v-else-if="line.account">{{
																line.account
															}}</template>
															<span v-else class="text-ink-red-6"
																>Nothing in ERPNext</span
															>
															<span
																v-if="line.reference_name"
																class="block text-p-xs text-ink-gray-5"
															>
																against {{ line.reference_type }}
																{{ line.reference_name }}
															</span>
														</td>
														<td
															class="kx-nums px-3 py-1.5 text-right text-ink-gray-8"
														>
															{{ drcr(line.amount) }}
														</td>
													</tr>
												</tbody>
											</table>
										</div>
										<ul v-if="detail.problems" class="text-p-sm text-ink-red-7">
											<li
												v-for="(p, i) in detail.problems.split('\n')"
												:key="i"
											>
												{{ p }}
											</li>
										</ul>
										<p v-if="detail.reason" class="text-p-sm text-ink-gray-7">
											Rejected by {{ detail.decided_by }}: {{ detail.reason }}
										</p>
										<p v-if="detail.erpnext_document" class="text-p-sm">
											<a
												:href="`/app/${slug(detail.erpnext_doctype)}/${
													detail.erpnext_document
												}`"
												target="_blank"
												class="text-ink-blue-7 underline"
											>
												{{ detail.erpnext_doctype }}
												{{ detail.erpnext_document }}
											</a>
										</p>
										<div
											v-if="canDecide && detail.status === 'Waiting'"
											class="flex flex-wrap items-center gap-2"
										>
											<Button
												variant="solid"
												theme="gray"
												:disabled="!!detail.problems"
												:loading="deciding"
												@click="approve(detail.name)"
											>
												Make a draft {{ detail.makes || 'Journal Entry' }}
											</Button>
											<Button
												variant="subtle"
												@click="rejecting = detail.name"
												>Reject</Button
											>
											<span
												v-if="detail.problems"
												class="text-p-xs text-ink-gray-5"
											>
												Fix what is listed in ERPNext, then read from Tally
												again.
											</span>
										</div>
									</div>
								</td>
							</tr>
						</template>
					</tbody>
				</table>
			</div>
			<EmptyState
				v-else
				:title="
					status === 'Waiting' ? 'Nothing waiting' : `Nothing ${status.toLowerCase()}`
				"
				description="Read from Tally to bring back what was keyed there since the last read."
			/>
		</template>

		<template v-else>
			<div class="mb-3 flex flex-wrap gap-1.5" role="tablist">
				<button
					v-for="tab in masterTabs"
					:key="tab"
					type="button"
					role="tab"
					:aria-selected="masterStatus === tab"
					class="rounded-4 border px-2.5 py-1 text-p-sm transition"
					:class="
						masterStatus === tab
							? 'border-outline-gray-4 bg-surface-gray-2 text-ink-gray-9'
							: 'border-outline-gray-2 text-ink-gray-6 hover:bg-surface-gray-1'
					"
					@click="chooseMaster(tab)"
				>
					{{ tab }}
					<span class="kx-nums ml-1 text-ink-gray-5">{{
						formatNumber(masterCounts[tab] || 0)
					}}</span>
				</button>
			</div>
			<div
				v-if="masters.length"
				class="overflow-x-auto rounded-4 border border-outline-gray-2"
			>
				<table class="w-full text-p-sm">
					<thead
						class="bg-surface-gray-1 text-left text-p-xs uppercase tracking-wide text-ink-gray-5"
					>
						<tr>
							<th class="px-3 py-2 font-medium">In Tally</th>
							<th class="px-3 py-2 font-medium">Under</th>
							<th class="px-3 py-2 font-medium">Becomes</th>
							<th class="px-3 py-2 font-medium">Status</th>
							<th class="px-3 py-2"></th>
						</tr>
					</thead>
					<tbody>
						<tr
							v-for="m in masters"
							:key="m.name"
							class="border-t border-outline-gray-1 align-top"
						>
							<td class="px-3 py-1.5 text-ink-gray-8">
								{{ m.tally_name }}
								<span class="block text-p-xs text-ink-gray-5">{{ m.kind }}</span>
							</td>
							<td class="px-3 py-1.5 text-ink-gray-7">{{ m.under || '-' }}</td>
							<td class="px-3 py-1.5 text-ink-gray-8">
								<template v-if="m.erpnext_document">
									{{ m.erpnext_doctype }} {{ m.erpnext_document }}
								</template>
								<template v-else>{{ m.becomes }}</template>
							</td>
							<td class="px-3 py-1.5">
								<Badge
									:theme="masterTone(m.status)"
									variant="subtle"
									:label="m.status"
								/>
								<p v-if="m.problems" class="mt-0.5 text-p-xs text-ink-red-6">
									{{ m.problems }}
								</p>
								<p v-else-if="m.notes" class="mt-0.5 text-p-xs text-ink-gray-5">
									{{ m.notes }}
								</p>
								<p v-if="m.reason" class="mt-0.5 text-p-xs text-ink-gray-5">
									{{ m.reason }}
								</p>
							</td>
							<td class="whitespace-nowrap px-3 py-1.5 text-right">
								<template v-if="canDecide && m.status === 'Waiting'">
									<Button
										size="sm"
										variant="solid"
										theme="gray"
										:disabled="!!m.problems"
										:loading="deciding"
										@click="approveMaster(m)"
									>
										Make {{ m.becomes }}
									</Button>
									<Button
										size="sm"
										variant="ghost"
										@click="rejectingMaster = m.name"
										>Reject</Button
									>
								</template>
							</td>
						</tr>
					</tbody>
				</table>
			</div>
			<EmptyState
				v-else
				title="Nothing here"
				description="Ledgers and stock items made in Tally that ERPNext has not got appear here after a read."
			/>
		</template>

		<Dialog
			:open="!!rejecting || !!rejectingMaster"
			:title="rejectingMaster ? 'Reject this ledger or item?' : 'Reject this voucher?'"
			:actions="[
				{ label: 'Reject', variant: 'solid', theme: 'red', onClick: reject },
				{ label: 'Cancel', variant: 'subtle', onClick: ({ close }) => close() },
			]"
			@update:open="(v: boolean) => !v && ((rejecting = ''), (rejectingMaster = ''))"
		>
			<FormControl
				type="textarea"
				label="Why"
				v-model="reason"
				placeholder="Keyed twice in Tally; the other one is already in ERPNext."
			/>
		</Dialog>
	</div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { Badge, Button, Dialog, ErrorMessage, FormControl, toast } from 'frappe-ui'

import EmptyState from '@/components/EmptyState.vue'
import PageHeader from '@/components/PageHeader.vue'
import { api, errorMessage, formatNumber } from '@/api'

const tabs = [
	{ status: 'Waiting', label: 'Waiting' },
	{ status: 'Not supported', label: 'Not supported' },
	{ status: 'Changed in Tally', label: 'Changed in Tally' },
	{ status: 'Cancelled in Tally', label: 'Cancelled in Tally' },
	{ status: 'Approved', label: 'Approved' },
	{ status: 'Rejected', label: 'Rejected' },
	{ status: 'From ERPNext', label: 'Sent from ERPNext' },
]

const status = ref('Waiting')
const rows = ref<any[]>([])
const counts = ref<Record<string, number>>({})
const canDecide = ref(false)
const savedFrom = ref<string | null>(null)
const fromDate = ref('')
const open = ref('')
const detail = ref<any>(null)
const error = ref('')
const reading = ref(false)
const deciding = ref(false)
const rejecting = ref('')
const reason = ref('')
const lastRead = ref('')
const rechecking = ref(false)

const view = ref<'vouchers' | 'masters'>('vouchers')
const masterTabs = ['Waiting', 'Approved', 'Rejected', 'In ERPNext']
const masterStatus = ref('Waiting')
const masters = ref<any[]>([])
const masterCounts = ref<Record<string, number>>({})
const rejectingMaster = ref('')
const views = [
	{ key: 'vouchers' as const, label: 'Vouchers', waiting: () => counts.value.Waiting || 0 },
	{
		key: 'masters' as const,
		label: 'Ledgers and items',
		waiting: () => masterCounts.value.Waiting || 0,
	},
]

function masterTone(s: string) {
	return (
		({ Waiting: 'orange', Approved: 'green', Rejected: 'gray', 'In ERPNext': 'blue' } as any)[
			s
		] || 'gray'
	)
}

async function loadMasters() {
	try {
		const r = await api('tally_erpnext_connector.api.inbox.masters', {
			status: masterStatus.value,
		})
		masters.value = r.rows
		masterCounts.value = r.counts
	} catch (e) {
		error.value = errorMessage(e)
	}
}

function switchView(v: 'vouchers' | 'masters') {
	view.value = v
	if (v === 'masters') loadMasters()
	else load()
}

function chooseMaster(s: string) {
	masterStatus.value = s
	loadMasters()
}

async function approveMaster(m: any) {
	deciding.value = true
	try {
		const r = await api('tally_erpnext_connector.api.inbox.approve_master', { name: m.name })
		toast.success(`${r.doctype} ${r.name} made. Waiting vouchers were checked again.`)
		await Promise.all([loadMasters(), load()])
	} catch (e) {
		error.value = errorMessage(e)
	} finally {
		deciding.value = false
	}
}

async function recheck() {
	rechecking.value = true
	try {
		const r = await api('tally_erpnext_connector.api.inbox.recheck')
		toast.info(
			r.ready
				? `${formatNumber(r.ready)} vouchers are ready now.`
				: 'Checked again; nothing new is ready.'
		)
		await Promise.all([load(), loadMasters()])
	} catch (e) {
		error.value = errorMessage(e)
	} finally {
		rechecking.value = false
	}
}

function tone(s: string) {
	return (
		{
			Waiting: 'orange',
			Approved: 'green',
			Rejected: 'gray',
			'Not supported': 'gray',
			'From ERPNext': 'blue',
			'Changed in Tally': 'red',
			'Cancelled in Tally': 'red',
		}[s] || 'gray'
	)
}

function money(value: number) {
	return Number(value || 0).toLocaleString('en-IN', {
		minimumFractionDigits: 2,
		maximumFractionDigits: 2,
	})
}

function slug(doctype: string) {
	return (doctype || '').toLowerCase().replace(/ /g, '-')
}

function isInvoice(makes: string) {
	return (makes || '').includes('Invoice')
}

/** Tally's sign: negative is a debit. */
function drcr(value: string) {
	const n = Number(value)
	if (!value || Number.isNaN(n)) return '-'
	return `${money(Math.abs(n))} ${n < 0 ? 'Dr' : 'Cr'}`
}

async function load() {
	try {
		const r = await api('tally_erpnext_connector.api.inbox.rows', { status: status.value })
		rows.value = r.rows
		counts.value = r.counts
		canDecide.value = r.can_decide
		savedFrom.value = r.from_date
		if (!fromDate.value && r.from_date) fromDate.value = r.from_date
	} catch (e) {
		error.value = errorMessage(e)
	}
}

function choose(s: string) {
	status.value = s
	open.value = ''
	detail.value = null
	load()
}

async function toggle(row: any) {
	if (open.value === row.name) {
		open.value = ''
		return
	}
	open.value = row.name
	detail.value = null
	try {
		detail.value = await api('tally_erpnext_connector.api.inbox.detail', { name: row.name })
	} catch (e) {
		error.value = errorMessage(e)
	}
}

async function readTally() {
	error.value = ''
	reading.value = true
	try {
		const changedDate = fromDate.value && fromDate.value !== savedFrom.value
		const r = await api('tally_erpnext_connector.api.inbox.read', {
			from_date: changedDate ? fromDate.value : null,
		})
		if (!r.success) {
			error.value = r.error
			return
		}
		const masterLine = r.masters_changed
			? ` ${formatNumber(r.ledgers || 0)} ledgers and ${formatNumber(
					r.items || 0
			  )} stock items ERPNext has not got.`
			: ''
		lastRead.value =
			(r.changed
				? `Read ${formatNumber(r.read)} vouchers: ${formatNumber(
						r.new
				  )} new, ${formatNumber(
						r.changed
				  )} changed after they were in ERPNext, ${formatNumber(
						r.cancelled
				  )} cancelled, ${formatNumber(r.ours)} sent from ERPNext.`
				: 'No voucher has changed in Tally since the last read.') + masterLine
		await Promise.all([load(), loadMasters()])
	} catch (e) {
		error.value = errorMessage(e)
	} finally {
		reading.value = false
	}
}

async function approve(name: string) {
	deciding.value = true
	try {
		const r = await api('tally_erpnext_connector.api.inbox.approve', { name })
		toast.success(`Draft ${r.name} made. Open it to check and submit.`)
		open.value = ''
		await load()
	} catch (e) {
		error.value = errorMessage(e)
		if (detail.value)
			detail.value = await api('tally_erpnext_connector.api.inbox.detail', { name })
	} finally {
		deciding.value = false
	}
}

async function reject() {
	try {
		if (rejectingMaster.value) {
			await api('tally_erpnext_connector.api.inbox.reject_master', {
				name: rejectingMaster.value,
				reason: reason.value,
			})
			rejectingMaster.value = ''
			reason.value = ''
			await loadMasters()
			return
		}
		await api('tally_erpnext_connector.api.inbox.reject', {
			name: rejecting.value,
			reason: reason.value,
		})
		rejecting.value = ''
		reason.value = ''
		open.value = ''
		await load()
	} catch (e) {
		error.value = errorMessage(e)
	}
}

onMounted(() => Promise.all([load(), loadMasters()]))
</script>
