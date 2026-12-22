import axios from 'axios'

/** 开发时走 Vite 代理；生产与后端同域 */
const api = axios.create({
  baseURL: '/api',
  timeout: 15000,
})

export type TaskStatus = 'idle' | 'running' | 'completed' | 'stopped' | 'error'

export interface LogEntry {
  ts?: string
  level: string
  message: string
}

export interface TaskMeta {
  stage?: string
  sale_time?: string
  remaining?: number
  next_in?: number
  ladder?: number
  page?: string
  page_status?: string
  alarm?: boolean
  phase?: number
  backend?: string
  dry_run?: boolean
  task_id?: string
  [key: string]: unknown
}

export interface TaskSnapshot {
  status: TaskStatus | string
  progress: number
  logs: LogEntry[]
  task_type?: string
  task_id?: string
  message?: string
  total_logs?: number
  offset?: number
  busy?: boolean
  meta?: TaskMeta
  server_time?: number
}

export async function getHealth() {
  const { data } = await api.get('/health')
  return data
}

export async function getConfig() {
  const { data } = await api.get('/config')
  return data
}

export async function saveConfig(config: unknown) {
  const { data } = await api.post('/config', config)
  return data
}

export async function startTicket(
  payload: Record<string, unknown> = { dry_run: true, backend: 'mock' },
) {
  const { data } = await api.post('/ticket/start', payload)
  return data
}

export async function stopTicket() {
  const { data } = await api.post('/ticket/stop')
  return data
}

/** 一键清除：停掉在跑的任务，并把状态/进度/日志清回空闲 */
export async function resetTicket() {
  const { data } = await api.post('/ticket/reset')
  return data
}

export async function getTicketLogs(offset = 0): Promise<TaskSnapshot> {
  const { data } = await api.get('/ticket/logs', { params: { offset } })
  return data
}

export async function installDependencies(packages: string[]) {
  const { data } = await api.post('/dependencies/install', { packages })
  return data
}

export async function getAiStatus() {
  const { data } = await api.get('/ai/status')
  return data
}

/** ---- 手机端（ADB）---- */
export interface DeviceInfo {
  ok: boolean
  adb: string
  serial: string
  devices: string[]
  resolution: string
  focus: string
  package: string
  package_installed: boolean
  vision_enabled: boolean
  vision_error: string
  coords: string
  error: string
}

export async function getDeviceStatus(): Promise<{ backend: string; device: DeviceInfo }> {
  const { data } = await api.get('/device/status')
  return data
}

export async function probeDevice() {
  const { data } = await api.post('/device/probe')
  return data
}

export async function getDeviceArtifacts() {
  const { data } = await api.get('/device/artifacts')
  return data
}

export function deviceShotUrl(path?: string) {
  return `/api/device/shot${path ? `?path=${encodeURIComponent(path)}` : ''}`
}

/** ---- 选项发现（场次 / 票档 / 观演人）---- */
export async function scanOptions(includeAttendees = false) {
  const { data } = await api.post('/options/scan', { include_attendees: includeAttendees })
  return data
}

export async function parseLinkOptions(url: string, fallbackScan = true) {
  // fallbackScan：链接读不到（分享渠道限制 / 接口限流）时，自动改从手机当前页面读
  const { data } = await api.post('/options/link', { url, fallback_scan: fallbackScan })
  return data
}

/** 读取当前详情页倒计时，识别开售时间 */
export async function detectSaleTime() {
  const { data } = await api.post('/options/saletime')
  return data
}

/** ---- 时间校准 / 一键体检 ---- */
export interface TimeStatus {
  ok: boolean
  offset: number
  offset_text: string
  source: string
  delay_ms: number
  checked_at: string
  error: string
}

export interface EnvCheckItem {
  key: string
  label: string
  ok: boolean
  value: string
  hint: string
}

export interface EnvCheckResult {
  ok: boolean
  items: EnvCheckItem[]
  checked_at: string
  failed: string[]
  error?: string
}

export async function getTimeStatus(): Promise<TimeStatus> {
  const { data } = await api.get('/time/status')
  return data
}

export async function syncTime(): Promise<TimeStatus> {
  const { data } = await api.post('/time/sync')
  return data
}

export async function checkEnv(): Promise<EnvCheckResult> {
  const { data } = await api.post('/env/check')
  return data
}

/** ---- 结果通知 / 日志清理 ---- */
export interface NotifyTestResult {
  ok: boolean
  enable: boolean
  sound: boolean
  webhook_enabled: boolean
  webhook_type: string
  message: string
  error: string
}

export async function testNotify(notify?: unknown): Promise<NotifyTestResult> {
  const { data } = await api.post('/notify/test', notify ? { notify } : {}, { timeout: 20000 })
  return data
}

export async function cleanLogs(keepDays = 7) {
  const { data } = await api.post('/logs/clean', { keep_days: keepDays })
  return data
}

/** ---- 预约自动开抢 ---- */
export interface ScheduleStatus {
  ok?: boolean
  enabled: boolean
  state: 'idle' | 'waiting' | 'starting' | 'started' | 'skipped' | 'expired' | 'error' | string
  message: string
  sale_text: string
  sale_at: number | null
  start_at: number | null
  pre_minutes: number
  task_id: string
  remaining: number | null
  to_sale: number | null
}

export async function getSchedule(): Promise<ScheduleStatus> {
  const { data } = await api.get('/schedule/status')
  return data
}

export async function setSchedule(saleTime: string, preMinutes = 10): Promise<ScheduleStatus> {
  const { data } = await api.post('/schedule', { sale_time: saleTime, pre_minutes: preMinutes })
  return data
}

export async function cancelSchedule(): Promise<ScheduleStatus> {
  const { data } = await api.post('/schedule/cancel')
  return data
}

/** 到支付页后的持续响铃：点「我知道了」停止 */
export async function ackNotify() {
  const { data } = await api.post('/notify/ack')
  return data
}

/** ---- PyTorch 一键部署 ---- */
export interface TorchPlan {
  flavor: string
  requested: string
  label: string
  index_url: string
  gpu_detected: boolean
  size_hint: string
  reason: string
  available: boolean
  checked: string[]
  suggest_flavor: string
  suggest_label: string
  python: string
  python_version: string
}

export interface TorchPlanResult {
  ok: boolean
  plan: TorchPlan
  preflight: { ok: boolean; items: any[]; failed: string[] }
}

export async function getTorchPlan(flavor = 'auto'): Promise<TorchPlanResult> {
  const { data } = await api.get('/ai/install/plan', { params: { flavor }, timeout: 90000 })
  return data
}

export async function installTorch(flavor = 'auto') {
  const { data } = await api.post('/ai/install', { flavor })
  return data
}

/** ---- 最近战绩 ---- */
export interface RunRecord {
  task_id: string
  task_type?: string
  status: 'completed' | 'error' | 'stopped' | string
  message: string
  backend?: string
  dry_run?: boolean
  sale_time?: string
  stage?: string
  started_at?: string
  ended_at?: string
  duration?: number
}

export async function getRuns(limit = 5): Promise<{ items: RunRecord[]; stats: any }> {
  const { data } = await api.get('/runs', { params: { limit } })
  return data
}

export async function loadAi(payload: { allow_download?: boolean; device?: string } = {}) {
  const { data } = await api.post('/ai/load', payload)
  return data
}

export async function runSlider(image?: string) {
  const { data } = await api.post('/ai/slider', image ? { image } : {})
  return data
}

export async function runDetect(image?: string) {
  const { data } = await api.post('/ai/detect', image ? { image } : {})
  return data
}

export default api
