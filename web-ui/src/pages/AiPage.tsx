import { useEffect, useRef, useState } from 'react'
import {
  Typography,
  Card,
  Button,
  Space,
  Descriptions,
  Tag,
  App,
  Row,
  Col,
  Statistic,
  Alert,
  Switch,
  Input,
  Progress,
  Select,
} from 'antd'
import {
  ReloadOutlined,
  CloudDownloadOutlined,
  AimOutlined,
  ThunderboltOutlined,
  DownloadOutlined,
  CheckCircleFilled,
  CloseCircleFilled,
  PauseCircleOutlined,
} from '@ant-design/icons'
import {
  getAiStatus,
  loadAi,
  runDetect,
  runSlider,
  getTorchPlan,
  installTorch,
  getTicketLogs,
  stopTicket,
  type LogEntry,
  type TorchPlanResult,
} from '../api'

const levelColor: Record<string, string> = {
  INFO: 'log-INFO',
  DEBUG: 'log-DEBUG',
  WARNING: 'log-WARNING',
  ERROR: 'log-ERROR',
  SYSTEM: 'log-SYSTEM',
  AI: 'log-AI',
  SUCCESS: 'log-SUCCESS',
}

export default function AiPage() {
  const { message } = App.useApp()
  const [loading, setLoading] = useState(false)
  const [data, setData] = useState<any>(null)
  const [allowDownload, setAllowDownload] = useState(false)
  const [lastResult, setLastResult] = useState<any>(null)
  const [imageB64, setImageB64] = useState('')

  // 一键部署状态
  const [planData, setPlanData] = useState<TorchPlanResult | null>(null)
  const [flavor, setFlavor] = useState('auto')
  const [installing, setInstalling] = useState(false)
  const [progress, setProgress] = useState(0)
  const [installStatus, setInstallStatus] = useState('idle')
  const [logs, setLogs] = useState<LogEntry[]>([])
  const offsetRef = useRef(0)
  const timerRef = useRef<number | null>(null)
  const logBoxRef = useRef<HTMLDivElement>(null)

  const refresh = async () => {
    setLoading(true)
    try {
      setData(await getAiStatus())
    } catch (e: any) {
      message.error(e?.message || '获取 AI 状态失败')
    } finally {
      setLoading(false)
    }
  }

  const loadPlan = async (f = flavor) => {
    try {
      setPlanData(await getTorchPlan(f))
    } catch {
      setPlanData(null)
    }
  }

  useEffect(() => {
    refresh()
    loadPlan('auto')
    return () => {
      if (timerRef.current) window.clearTimeout(timerRef.current)
    }
  }, [])

  useEffect(() => {
    if (logBoxRef.current) {
      logBoxRef.current.scrollTop = logBoxRef.current.scrollHeight
    }
  }, [logs])

  const pollInstall = async () => {
    try {
      const snap = await getTicketLogs(offsetRef.current)
      if (snap.logs?.length) {
        offsetRef.current += snap.logs.length
        setLogs((prev) => [...prev, ...snap.logs])
      }
      setInstallStatus(String(snap.status))
      setProgress(snap.progress || 0)
      if (['completed', 'error', 'stopped', 'idle'].includes(String(snap.status))) {
        setInstalling(false)
        refresh()
        loadPlan()
        return
      }
      timerRef.current = window.setTimeout(pollInstall, 600)
    } catch {
      timerRef.current = window.setTimeout(pollInstall, 1500)
    }
  }

  const onInstall = async () => {
    setLogs([])
    offsetRef.current = 0
    setProgress(0)
    setInstallStatus('running')
    try {
      const res = await installTorch(flavor)
      if (res?.status !== 'started') {
        message.error(res?.message || '启动安装失败')
        setInstallStatus('error')
        return
      }
      setInstalling(true)
      message.success('开始安装，进度看下面日志（首次下载较慢）')
      pollInstall()
    } catch (e: any) {
      message.error(e?.response?.data?.message || e?.message || '启动安装失败')
      setInstallStatus('error')
    }
  }

  const onStopInstall = async () => {
    try {
      await stopTicket()
      message.info('已发送停止指令')
    } catch (e: any) {
      message.error(e?.message || '停止失败')
    }
  }

  const onLoad = async () => {
    setLoading(true)
    try {
      const res = await loadAi({ allow_download: allowDownload })
      setData((prev: any) => ({ ...prev, engine: res.engine }))
      message.success(res.engine?.mock_mode ? '已进入 Mock 模式' : '模型已加载')
      await refresh()
    } catch (e: any) {
      message.error(e?.response?.data?.message || e?.message || '加载失败')
    } finally {
      setLoading(false)
    }
  }

  const onSlider = async () => {
    setLoading(true)
    try {
      const res = await runSlider(imageB64 || undefined)
      setLastResult(res)
      message.success(res.message || `offset=${res.offset_px}`)
    } catch (e: any) {
      message.error(e?.message || '滑块求解失败')
    } finally {
      setLoading(false)
    }
  }

  const onDetect = async () => {
    setLoading(true)
    try {
      const res = await runDetect(imageB64 || undefined)
      setLastResult(res)
      message.success(`检测到 ${res.count ?? 0} 个目标`)
    } catch (e: any) {
      message.error(e?.message || '检测失败')
    } finally {
      setLoading(false)
    }
  }

  const env = data?.environment || {}
  const engine = data?.engine || {}
  const torch = env.torch || {}
  const gpu = env.gpu || {}
  const plan = planData?.plan
  const preflight = planData?.preflight

  return (
    <>
      {/* ---------- 一键部署 ---------- */}
      <Card
        className="card-gap"
        title={
          <Space size={8}>
            <DownloadOutlined />
            <span>识别环境（可选）</span>
            {torch.installed ? (
              <Tag color="success" style={{ marginInlineEnd: 0 }}>
                已部署
              </Tag>
            ) : (
              <Tag color="warning" style={{ marginInlineEnd: 0 }}>
                未部署
              </Tag>
            )}
          </Space>
        }
        extra={
          <Button icon={<ReloadOutlined />} size="small" onClick={() => { refresh(); loadPlan() }}>
            刷新状态
          </Button>
        }
      >
        {torch.installed ? (
          <div className="result-banner ok" style={{ marginBottom: 12 }}>
            <CheckCircleFilled />
            <div>
              <b>PyTorch {torch.version} 已就绪</b>
              <div>
                {torch.cuda_available
                  ? `CUDA 可用 · ${gpu.name || torch.device_name || 'GPU'}`
                  : '当前为 CPU 模式：功能一样，识别速度慢一些'}
                {env.ultralytics?.installed ? ' · YOLO 依赖已安装' : ' · 还缺 ultralytics'}
              </div>
            </div>
          </div>
        ) : (
          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 12 }}
            message="识别功能还没装好（不影响抢票）"
            description="点下面的「一键安装」就会自动下载安装 PyTorch 和 YOLO，装完回本页点「加载引擎」即可。整个抢票流程不需要它也能跑。"
          />
        )}

        {plan && (
          <div className="install-box">
            <div className="install-title">
              <ThunderboltOutlined style={{ color: '#f5325b' }} />
              <span>
                推荐方案：{plan.label}（{plan.size_hint}）
              </span>
            </div>
            <div className="install-meta">
              {plan.reason} · Python {plan.python_version}
            </div>

            {!plan.available && (
              <Alert
                type="warning"
                showIcon
                message={`当前的 ${plan.label} 没有适配 Python ${plan.python_version} 的安装包`}
                description={
                  plan.suggest_label
                    ? `安装时会自动改用 ${plan.suggest_label}，不用你操心。`
                    : '建议先升级 Python 版本，或换一台电脑。'
                }
              />
            )}

            {preflight?.items?.length ? (
              <div className="env-list">
                {preflight.items.map((item: any) => (
                  <div className="env-item" key={item.key}>
                    {item.ok ? (
                      <CheckCircleFilled style={{ color: '#18a957' }} />
                    ) : (
                      <CloseCircleFilled style={{ color: '#e5484d' }} />
                    )}
                    <span className="env-label" style={{ minWidth: 130 }}>
                      {item.label}
                    </span>
                    <span className="muted">{item.value}</span>
                    {!item.ok && item.hint && <div className="env-hint">{item.hint}</div>}
                  </div>
                ))}
              </div>
            ) : null}

            <Space wrap>
              <Select
                style={{ width: 200 }}
                value={flavor}
                onChange={(v) => {
                  setFlavor(v)
                  loadPlan(v)
                }}
                options={[
                  { value: 'auto', label: '自动选择（推荐）' },
                  { value: 'cpu', label: 'CPU 版（约 220 MB）' },
                  { value: 'cu128', label: 'CUDA 12.8（约 2.6 GB）' },
                  { value: 'cu126', label: 'CUDA 12.6（约 2.6 GB）' },
                ]}
              />
              <Button
                type="primary"
                icon={<DownloadOutlined />}
                loading={installing}
                onClick={onInstall}
                disabled={installing}
              >
                {torch.installed ? '重新安装 / 升级' : '一键安装'}
              </Button>
              {installing && (
                <Button danger icon={<PauseCircleOutlined />} onClick={onStopInstall}>
                  停止
                </Button>
              )}
              <span className="muted">CUDA 版需要较新的显卡驱动；不确定就选自动</span>
            </Space>

            {(installing || logs.length > 0) && (
              <>
                <Progress
                  percent={progress}
                  size="small"
                  status={installStatus === 'error' ? 'exception' : installing ? 'active' : undefined}
                />
                <div className="log-terminal log-terminal-sm" ref={logBoxRef}>
                  {logs.length === 0 && <div className="muted">正在启动安装进程…</div>}
                  {logs.map((log, idx) => (
                    <div className="log-line" key={idx}>
                      <span className="log-time">[{log.ts || '--:--'}]</span>
                      <span className={levelColor[log.level] || 'log-INFO'}>[{log.level}] </span>
                      {log.message}
                    </div>
                  ))}
                </div>
                {installStatus === 'completed' && (
                  <Alert
                    type="success"
                    showIcon
                    message="装好了！现在点下面「加载引擎」就能用 YOLO"
                    description="首次加载会自动下载 yolov8n.pt 小模型（约 6 MB）。"
                  />
                )}
                {installStatus === 'error' && !installing && (
                  <Alert
                    type="error"
                    showIcon
                    message="安装没有完成"
                    description="看日志最后几行：多为网络中断。可以再点一次「一键安装」重试，或改用 CPU 版。"
                  />
                )}
              </>
            )}
          </div>
        )}
      </Card>

      <Row gutter={[16, 16]}>
        <Col xs={24} md={8}>
          <Card loading={loading}>
            <Statistic
              title="CUDA 可用"
              value={torch.cuda_available ? 'Yes' : 'No'}
              prefix={<ThunderboltOutlined />}
              valueStyle={{ color: torch.cuda_available ? '#1677ff' : undefined }}
            />
          </Card>
        </Col>
        <Col xs={24} md={8}>
          <Card loading={loading}>
            <Statistic title="推荐设备" value={env.recommend_device || '-'} />
          </Card>
        </Col>
        <Col xs={24} md={8}>
          <Card loading={loading}>
            <Statistic
              title="引擎模式"
              value={engine.engine_loaded ? 'YOLO' : engine.mock_mode ? 'Mock' : '未加载'}
            />
          </Card>
        </Col>
      </Row>

      <Card
        title="环境详情"
        className="card-gap"
        style={{ marginTop: 16 }}
        extra={
          <Button icon={<ReloadOutlined />} onClick={refresh} loading={loading}>
            刷新
          </Button>
        }
      >
        <Descriptions column={{ xs: 1, md: 2 }} size="small">
          <Descriptions.Item label="GPU">{gpu.name || '—'}</Descriptions.Item>
          <Descriptions.Item label="驱动">{gpu.driver || '—'}</Descriptions.Item>
          <Descriptions.Item label="显存">
            {gpu.memory_total_mb ? `${gpu.memory_used_mb ?? '?'} / ${gpu.memory_total_mb} MB` : '—'}
          </Descriptions.Item>
          <Descriptions.Item label="PyTorch">
            {torch.installed ? (
              <Space>
                <Tag color="blue">{torch.version}</Tag>
                <span>cuda={String(torch.cuda_available)}</span>
              </Space>
            ) : (
              '未安装'
            )}
          </Descriptions.Item>
          <Descriptions.Item label="ultralytics">
            {env.ultralytics?.installed ? env.ultralytics.version : '未安装'}
          </Descriptions.Item>
          <Descriptions.Item label="OpenCV">
            {env.opencv?.installed ? env.opencv.version : '未安装'}
          </Descriptions.Item>
          <Descriptions.Item label="权重">{engine.weights || '—'}</Descriptions.Item>
          <Descriptions.Item label="权重存在">
            {engine.weights_exists ? <Tag color="success">是</Tag> : <Tag>否</Tag>}
          </Descriptions.Item>
          <Descriptions.Item label="说明" span={2}>
            {env.message || engine.load_error || '—'}
          </Descriptions.Item>
        </Descriptions>
      </Card>

      <Card title="模型操作" style={{ marginTop: 16 }}>
        <Space wrap style={{ marginBottom: 12 }}>
          <span>允许下载 yolov8n.pt</span>
          <Switch checked={allowDownload} onChange={setAllowDownload} />
          <Button type="primary" icon={<CloudDownloadOutlined />} onClick={onLoad} loading={loading}>
            加载引擎
          </Button>
          <Button icon={<AimOutlined />} onClick={onSlider} loading={loading}>
            滑块求解
          </Button>
          <Button onClick={onDetect} loading={loading}>
            通用检测
          </Button>
        </Space>
        <Input.TextArea
          rows={3}
          placeholder="可选：粘贴 base64 / dataURL 图片；留空则使用 mock 输入"
          value={imageB64}
          onChange={(e) => setImageB64(e.target.value)}
        />
        {lastResult && (
          <pre
            style={{
              marginTop: 12,
              background: '#fafafa',
              borderRadius: 8,
              padding: 12,
              maxHeight: 280,
              overflow: 'auto',
              fontSize: 12,
            }}
          >
            {JSON.stringify(lastResult, null, 2)}
          </pre>
        )}
      </Card>
    </>
  )
}
