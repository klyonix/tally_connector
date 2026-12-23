<template>
	<div>
		<PageHeader
			title="Move from Tally"
			subtitle="Bring a company's chart of accounts, parties and balances out of Tally into an empty ERPNext company."
		/>

		<ErrorMessage v-if="error" :message="error" class="mb-4" />

		<section class="mb-4 rounded-4 border border-outline-gray-2 p-4">
			<div class="grid gap-4 md:grid-cols-2">
				<div
					v-for="slot in slots"
					:key="slot.key"
					class="rounded-4 border border-dashed p-4"
					:class="
						slot.dragging ? 'border-brand-400 bg-brand-50' : 'border-outline-gray-2'
					"
					@dragover.prevent="slot.dragging = true"
					@dragleave.prevent="slot.dragging = false"
					@drop.prevent="onDrop(slot, $event)"
				>
					<p class="text-base-medium text-ink-gray-8">{{ slot.title }}</p>
					<p class="mt-0.5 text-p-sm text-ink-gray-6">{{ slot.hint }}</p>
					<div class="mt-3 flex items-center gap-2">
						<input
							:ref="(el) => (slot.input = el as HTMLInputElement)"
							type="file"
							accept=".xml,.zip,text/xml,application/xml,application/zip"
							hidden
							@change="onPick(slot, $event)"
						/>
						<Button size="sm" variant="subtle" @click="slot.input?.click()">
							{{ slot.file ? 'Choose another' : 'Choose file' }}
						</Button>
						<Button
							v-if="slot.file && !slot.required"
							size="sm"
							variant="ghost"
							@click="clear(slot)"
							>Remove</Button
						>
					</div>
					<p v-if="slot.file" class="mt-2 truncate font-mono text-p-xs text-ink-gray-6">
						{{ slot.file.name }} · {{ formatSize(slot.file.size) }}
					</p>
				</div>
			</div>

			<div class="mt-4 flex flex-wrap items-end gap-4">
				<div class="w-[10rem]">
					<FormControl type="date" label="Balances as on" v-model="asOn" />
				</div>
				<FormControl
					type="checkbox"
					label="Make addresses for parties"
					v-model="withAddresses"
				/>
			</div>
			<p class="mt-2.5 text-p-xs text-ink-gray-5">
				Into <b class="text-ink-gray-7">{{ app.company || 'no company chosen' }}</b
				>, from the company switcher. It has to be a company with nothing in its ledger yet.
				With a day book, the balances are carried to its last day, which is filled in for
				you.
			</p>

			<div class="mt-4 flex flex-wrap items-center gap-2">
				<Button :disabled="!masters.file" :loading="previewing" @click="runPreview"
					>Preview</Button
				>
				<Button
					variant="solid"
					theme="gray"
					:disabled="!canStart"
					:loading="starting"
					@click="confirming = true"
				>
					Move the books
				</Button>
				<span v-if="preview && stale" class="text-p-xs text-ink-amber-7">
					Something changed since the preview. Preview again before moving.
				</span>
			</div>
		</section>

		<template v-if="preview">
			<div class="mb-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
				<div
					v-for="tile in tiles"
					:key="tile.label"
					class="rounded-4 border border-outline-gray-2 p-3"
				>
					<p class="text-p-xs uppercase tracking-wide text-ink-gray-5">
						{{ tile.label }}
					</p>
					<p class="kx-nums mt-1 text-lg-semibold text-ink-gray-9">{{ tile.value }}</p>
					<p class="mt-0.5 text-p-xs text-ink-gray-5">{{ tile.hint }}</p>
				</div>
			</div>

			<section class="mb-4 rounded-4 border border-outline-gray-2 p-4 text-p-sm">
				<dl class="grid gap-x-6 gap-y-2 sm:grid-cols-[max-content_1fr]">
					<dt class="text-ink-gray-5">From the Tally company</dt>
					<dd class="text-ink-gray-8">
						{{ preview.source.masters || 'The masters file does not say' }}
						<span
							v-if="
								preview.source.vouchers &&
								preview.source.vouchers !== preview.source.masters
							"
							class="ml-1 text-ink-red-6"
						>
							and the day book is from {{ preview.source.vouchers }}
						</span>
					</dd>
					<template v-if="preview.period.from">
						<dt class="text-ink-gray-5">Day book</dt>
						<dd class="text-ink-gray-8">
							{{ preview.period.from }} to {{ preview.period.to }},
							{{ formatNumber(preview.counts.vouchers) }} vouchers
							<span v-if="preview.counts.skipped_vouchers" class="text-ink-gray-5">
								({{ formatNumber(preview.counts.skipped_vouchers) }} cancelled or
								optional, left out)
							</span>
						</dd>
					</template>
					<dt class="text-ink-gray-5">Result for the period</dt>
					<dd class="kx-nums text-ink-gray-8">
						{{ drcr(preview.profit_and_loss) }}, posted once to Profit &amp; Loss A/c
					</dd>
					<dt class="text-ink-gray-5">Balances total</dt>
					<dd class="kx-nums text-ink-gray-8">
						{{
							Number(preview.trial_balance) === 0
								? 'Nought, as they should'
								: drcr(preview.trial_balance)
						}}
					</dd>
				</dl>
			</section>

			<section class="mb-6">
				<h2 class="mb-2 text-base-semibold text-ink-gray-8">Before it moves</h2>
				<p
					v-if="!preview.findings.length"
					class="rounded-4 border border-outline-green-3 bg-surface-green-1 p-3 text-p-sm text-ink-green-8"
				>
					Nothing in these files or in {{ preview.company }} is in the way.
				</p>
				<ul v-else class="flex flex-col gap-2">
					<li
						v-for="row in preview.findings"
						:key="row.severity + row.check"
						class="rounded-4 border p-3 text-p-sm"
						:class="
							row.severity === 'blocking'
								? 'border-outline-red-3 bg-surface-red-1'
								: 'border-outline-gray-2'
						"
					>
						<div class="flex flex-wrap items-center gap-2">
							<Badge
								:theme="
									row.severity === 'blocking'
										? 'red'
										: row.severity === 'warning'
										? 'orange'
										: 'gray'
								"
								variant="subtle"
								:label="severityLabel(row.severity)"
							/>
							<span class="font-medium text-ink-gray-8">{{ row.check }}</span>
							<span class="kx-nums text-ink-gray-5"
								>× {{ formatNumber(row.count) }}</span
							>
						</div>
						<ul class="mt-2 flex flex-col gap-1 text-ink-gray-7">
							<li v-for="(ex, i) in row.examples" :key="i">
								<span class="font-medium">{{ ex.subject }}</span
								>: {{ ex.detail }}
							</li>
							<li v-if="row.count > row.examples.length" class="text-ink-gray-5">
								and {{ formatNumber(row.count - row.examples.length) }} more like
								these
							</li>
						</ul>
					</li>
				</ul>
			</section>

			<section v-if="preview.top_groups.length" class="mb-6">
				<h2 class="mb-1 text-base-semibold text-ink-gray-8">Where the chart lands</h2>
				<p class="mb-2 text-p-sm text-ink-gray-6">
					Tally's primary groups and the ERPNext root each goes under, read from the
					group's own nature in Tally rather than its name.
				</p>
				<div class="overflow-x-auto rounded-4 border border-outline-gray-2">
					<table class="w-full text-p-sm">
						<thead
							class="bg-surface-gray-1 text-left text-p-xs uppercase tracking-wide text-ink-gray-5"
						>
							<tr>
								<th class="px-3 py-2 font-medium">Tally group</th>
								<th class="px-3 py-2 font-medium">ERPNext root</th>
								<th class="px-3 py-2 font-medium">Account type</th>
							</tr>
						</thead>
						<tbody>
							<tr
								v-for="g in preview.top_groups"
								:key="g.name"
								class="border-t border-outline-gray-1"
							>
								<td class="px-3 py-1.5 text-ink-gray-8">{{ g.name }}</td>
								<td class="px-3 py-1.5 text-ink-gray-7">{{ g.root_type }}</td>
								<td class="px-3 py-1.5 text-ink-gray-6">
									{{ g.account_type || '-' }}
								</td>
							</tr>
						</tbody>
					</table>
				</div>
			</section>
		</template>

		<section v-if="job" class="mb-6 rounded-4 border border-outline-gray-2 p-4">
			<JobProgress :job="job" />
			<div class="mt-3 flex flex-wrap gap-2">
				<Button size="sm" variant="subtle" @click="jobsStore.focus(job)"
					>View details</Button
				>
			</div>

			<template v-if="result">
				<p
					v-if="result.error"
					class="mt-4 rounded-4 border border-outline-red-3 bg-surface-red-1 p-3 text-p-sm text-ink-red-8"
				>
					The move stopped: {{ result.error }}
					<span v-if="result.created?.length">
						It had made {{ formatNumber(result.created.length) }} records by then, which
						are listed on the log in the order they were made.
					</span>
				</p>
				<template v-else>
					<p
						v-if="!result.differences?.length"
						class="mt-4 rounded-4 border border-outline-green-3 bg-surface-green-1 p-3 text-p-sm text-ink-green-8"
					>
						Every ledger in {{ app.company }} now holds what Tally said:
						{{ formatNumber(result.accounts) }} accounts and
						{{ formatNumber(result.customers + result.suppliers) }} parties made, and
						{{ formatNumber(result.balances) }} balances posted in
						{{ formatNumber(result.entries?.length) }} opening
						{{ result.entries?.length === 1 ? 'entry' : 'entries' }}.
					</p>
					<p
						v-if="Number(result.left_in_temporary_opening)"
						class="mt-2 text-p-sm text-ink-amber-7"
					>
						{{ result.temporary_opening }} holds
						{{ drcr(result.left_in_temporary_opening) }}, the difference in Tally's own
						opening balances, for somebody to clear.
					</p>
					<div
						v-if="result.differences?.length"
						class="mt-4 overflow-x-auto rounded-4 border border-outline-gray-2"
					>
						<table class="w-full text-p-sm">
							<thead
								class="bg-surface-gray-1 text-left text-p-xs uppercase tracking-wide text-ink-gray-5"
							>
								<tr>
									<th class="px-3 py-2 font-medium">Ledger</th>
									<th class="px-3 py-2 text-right font-medium">Tally</th>
									<th class="px-3 py-2 text-right font-medium">ERPNext</th>
									<th class="px-3 py-2 text-right font-medium">Difference</th>
								</tr>
							</thead>
							<tbody>
								<tr
									v-for="row in result.differences"
									:key="row.ledger"
									class="border-t border-outline-gray-1"
								>
									<td class="px-3 py-1.5 text-ink-gray-8">{{ row.ledger }}</td>
									<td class="kx-nums px-3 py-1.5 text-right">
										{{ drcr(row.tally) }}
									</td>
									<td class="kx-nums px-3 py-1.5 text-right">
										{{ drcr(row.erpnext) }}
									</td>
									<td
										class="kx-nums px-3 py-1.5 text-right font-medium text-ink-red-6"
									>
										{{ drcr(row.difference) }}
									</td>
								</tr>
							</tbody>
						</table>
					</div>
				</template>
			</template>
		</section>

		<Dialog
			v-model:open="confirming"
			:title="`Move these books into ${app.company}?`"
			:actions="[
				{ label: 'Move the books', variant: 'solid', theme: 'red', onClick: start },
				{ label: 'Cancel', variant: 'subtle', onClick: ({ close }) => close() },
			]"
		>
			<p class="text-p-base text-ink-gray-7">
				This makes {{ formatNumber(accountCount) }} accounts and
				{{ formatNumber(partyCount) }} parties in {{ app.company }}, and posts
				{{ formatNumber(preview?.counts.balances) }} balances as on {{ asOn }} as submitted
				opening entries. There is no undo button: taking it out again means cancelling the
				entries and deleting the records, which the log lists.
			</p>
		</Dialog>
	</div>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import {
	Badge,
	Button,
	Dialog,
	ErrorMessage,
	FileUploadHandler,
	FormControl,
	toast,
} from 'frappe-ui'

import JobProgress from '@/components/JobProgress.vue'
import PageHeader from '@/components/PageHeader.vue'
import { api, errorMessage, formatNumber } from '@/api'
import { appStore } from '@/stores/app'
import { jobsStore } from '@/stores/jobs'

type Slot = {
	key: string
	title: string
	hint: string
	required: boolean
	file: File | null
	url: string
	dragging: boolean
	input: HTMLInputElement | null
}

const app = appStore.state
const masters = reactive<Slot>({
	key: 'masters',
	title: 'Masters export',
	hint: 'Groups, ledgers and their opening balances. In Tally: Export > Masters, as XML.',
	required: true,
	file: null,
	url: '',
	dragging: false,
	input: null,
})
const dayBook = reactive<Slot>({
	key: 'day_book',
	title: 'Day book (optional)',
	hint: 'The vouchers since the books began, to carry the balances forward. Export > Transactions > Day Book, as XML.',
	required: false,
	file: null,
	url: '',
	dragging: false,
	input: null,
})
const slots = [masters, dayBook]

const asOn = ref('')
const withAddresses = ref(true)
const preview = ref<any>(null)
const previewedWith = ref('')
const result = ref<any>(null)
const jobName = ref('')
const error = ref('')
const previewing = ref(false)
const starting = ref(false)
const confirming = ref(false)

const job = computed(() => (jobName.value ? jobsStore.get(jobName.value, 'import') : null))
const inputs = computed(() =>
	JSON.stringify([
		app.company,
		masters.url,
		dayBook.url,
		masters.file?.name,
		dayBook.file?.name,
		asOn.value,
	])
)
const stale = computed(() => previewedWith.value !== inputs.value)
const canStart = computed(() => preview.value?.can_import && !stale.value && !starting.value)
const accountCount = computed(() =>
	preview.value ? preview.value.counts.groups + preview.value.counts.ledgers : 0
)
const partyCount = computed(() =>
	preview.value ? preview.value.counts.customers + preview.value.counts.suppliers : 0
)

const tiles = computed(() => {
	const c = preview.value?.counts || {}
	return [
		{
			label: 'Accounts',
			value: formatNumber(accountCount.value),
			hint: `${formatNumber(c.groups)} groups, ${formatNumber(c.ledgers)} ledgers`,
		},
		{
			label: 'Customers',
			value: formatNumber(c.customers),
			hint: 'From the ledgers under Sundry Debtors',
		},
		{
			label: 'Suppliers',
			value: formatNumber(c.suppliers),
			hint: 'From the ledgers under Sundry Creditors',
		},
		{
			label: 'Balances',
			value: formatNumber(c.balances),
			hint: preview.value?.as_on ? `As on ${preview.value.as_on}` : 'Choose a date',
		},
	]
})

function severityLabel(severity: string) {
	return severity === 'blocking'
		? 'Stops the move'
		: severity === 'warning'
		? 'Worth a look'
		: 'Note'
}

function drcr(value: string | number | null | undefined) {
	const n = Number(value)
	if (value === null || value === undefined || Number.isNaN(n)) return '-'
	if (n === 0) return '0.00'
	const text = Math.abs(n).toLocaleString('en-IN', {
		minimumFractionDigits: 2,
		maximumFractionDigits: 2,
	})
	return `${text} ${n < 0 ? 'Dr' : 'Cr'}`
}

function formatSize(bytes: number) {
	return bytes >= 1 << 20
		? `${(bytes / (1 << 20)).toFixed(1)} MB`
		: `${Math.max(1, Math.round(bytes / 1024))} KB`
}

function take(slot: Slot, f: File | undefined | null) {
	if (!f) return
	if (!/\.(xml|zip)$/i.test(f.name)) {
		error.value =
			'That is not an export. Tally writes .xml, and a .zip holding one is read too.'
		return
	}
	error.value = ''
	slot.file = f
	slot.url = ''
}

function onDrop(slot: Slot, e: DragEvent) {
	slot.dragging = false
	take(slot, e.dataTransfer?.files?.[0])
}

function onPick(slot: Slot, e: Event) {
	take(slot, (e.target as HTMLInputElement).files?.[0])
}

function clear(slot: Slot) {
	slot.file = null
	slot.url = ''
	if (slot.input) slot.input.value = ''
}

async function upload(slot: Slot) {
	if (slot.url || !slot.file) return slot.url
	const doc = await new FileUploadHandler().upload(slot.file, {
		private: true,
		folder: 'Home/Attachments',
	})
	slot.url = doc.file_url
	return slot.url
}

async function runPreview() {
	error.value = ''
	previewing.value = true
	try {
		await upload(masters)
		await upload(dayBook)
		const r = await api('tally_erpnext_connector.api.move.preview', {
			masters_url: masters.url,
			vouchers_url: dayBook.url || null,
			company: app.company,
			as_on: asOn.value || null,
		})
		preview.value = r
		if (!asOn.value && r.as_on) asOn.value = r.as_on
		previewedWith.value = inputs.value
	} catch (e) {
		error.value = errorMessage(e)
	} finally {
		previewing.value = false
	}
}

async function start() {
	confirming.value = false
	error.value = ''
	starting.value = true
	result.value = null
	try {
		const r = await api('tally_erpnext_connector.api.move.start', {
			masters_url: masters.url,
			vouchers_url: dayBook.url || null,
			company: app.company,
			as_on: asOn.value,
			with_addresses: withAddresses.value ? 1 : 0,
		})
		jobName.value = r.log
		await jobsStore.track(r.log, 'import', false)
		toast.info('The move is running in the background. You can leave this page.')
	} catch (e) {
		error.value = errorMessage(e)
	} finally {
		starting.value = false
	}
}

// The result is read once the job stops, from the log, so it is the same
// whether this page watched the whole run or was opened after it.
watch(
	() => job.value?.running,
	async (running, was) => {
		if (running === false && was !== false && jobName.value) {
			try {
				const row = await api('tally_erpnext_connector.api.jobs.detail', {
					name: jobName.value,
					kind: 'import',
				})
				result.value = row.result || {
					error: row.error || 'The move finished without a result.',
				}
			} catch (e) {
				error.value = errorMessage(e)
			}
		}
	}
)
</script>
