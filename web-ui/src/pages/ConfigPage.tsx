import { useEffect, useState } from 'react'
import {
  Form,
  Input,
  InputNumber,
  Switch,
  Button,
  Space,
  App,
  Row,
  Col,
  Select,
  Collapse,
  Tag,
  Alert,
} from 'antd'
import {
  SaveOutlined,
  ReloadOutlined,
  DownloadOutlined,
  ScanOutlined,
  LinkOutlined,
  CloudDownloadOutlined,
  ThunderboltOutlined,
  CheckCircleFilled,
  CloseCircleFilled,
  BellOutlined,
  DeleteOutlined,
} from '@ant-design/icons'
import {
  getConfig,
  saveConfig,
  scanOptions,
  parseLinkOptions,
  installDependencies,
  detectSaleTime,
  syncTime,
  checkEnv,
  testNotify,
  cleanLogs,
} from '../api'

/** 兼容 2026-12-31 20:00 / 12-31 20:00 两种写法，解析不出来返回 null */
function parseSaleStamp(text?: string): number | null {
  if (!text) return null
  const raw = String(text).trim().replace(/\//g, '-')
  const normalized = /^\d{2}-\d{2}\s+\d{2}:\d{2}/.test(raw)
    ? `${new Date().getFullYear()}-${raw}`
    : raw
  const stamp = new Date(normalized.replace(' ', 'T')).getTime()
  return Number.isNaN(stamp) ? null : stamp
}

function flattenForForm(cfg: any) {
  const acc = cfg?.accounts?.acc_primary || Object.values(cfg?.accounts || {})[0] || {}
  const target = (acc as any).target || {}
  const cred = (acc as any).credentials || {}
  const proxy = (acc as any).proxy || {}
  const strategy = cfg?.strategy || {}
  const dash = cfg?.global?.dashboard || {}
  const deps = cfg?.dependencies || {}
  const mob = cfg?.mobile || {}

  return {
    log_level: cfg?.global?.log_level || 'INFO',
    timezone: cfg?.global?.timezone || 'Asia/Shanghai',
    ntp_servers: (cfg?.global?.ntp_servers || []).join(','),
    dashboard_enable: dash.enable !== false,
    dashboard_host: dash.host || '127.0.0.1',
    dashboard_port: dash.port || 8765,
    platform: (acc as any).platform || 'damai',
    mobile: cred.mobile || '',
    password: cred.password || '',
    event_url: target.event_url || '',
    date_priorities: (target.priorities?.date || [1]).join(','),
    session_priorities: (target.priorities?.session || [1]).join(','),
    tickets: target.tickets || 1,
    viewers: (target.viewers || [0]).join(','),
    proxy_type: proxy.type || 'direct',
    proxy_addr: proxy.addr || '',
    auto_strike: strategy.auto_strike !== false,
    strike_time: strategy.strike_time || '',
    ai_enabled: !!strategy.ai_enabled,
    max_retries: strategy.max_retries || 180,
    auto_install: !!deps.auto_install,
    packages: (deps.packages || []).join('\n'),
    backend: cfg?.backend || 'mobile',
    adb_path: mob.adb || 'adb',
    devices: (mob.devices || []).join(','),
    serial: mob.serial || '',
    pkg: mob.package || 'cn.damai',
    mobile_sale_time: mob.sale_time || '',
    lead_ms: mob.lead_ms ?? 250,
    ntp_enable: mob.ntp_enable !== false,
    mobile_ntp_servers: (mob.ntp_servers || []).join(','),
    skip_tier: !!mob.skip_tier,
    skip_attendee: !!mob.skip_attendee,
    auto_submit: mob.auto_submit !== false,
    max_attempts: mob.max_attempts ?? 600,
    attempt_interval: mob.attempt_interval ?? 0.15,
    submit_max_tries: mob.submit_max_tries ?? 2,
    submit_verify_seconds: mob.submit_verify_seconds ?? 1.2,
    monitor_interval: mob.monitor_interval ?? 0.4,
    preheat_seconds: mob.preheat_seconds ?? 30,
    vision_enabled: mob.vision?.enabled !== false,
    session_priority: mob.session_priority || [],
    tier_priority: mob.tier_priority || [],
    attendee_priority: mob.attendee_priority || [],
    notify_enable: mob.notify?.enable !== false,
    notify_sound: mob.notify?.sound !== false,
    notify_webhook_enable: !!mob.notify?.webhook?.enable,
    notify_webhook_type: mob.notify?.webhook?.type || 'wecom',
    notify_webhook_url: mob.notify?.webhook?.url || '',
    _raw: cfg,
  }
}

function buildConfigFromForm(values: any, prev: any) {
  const parseList = (s: string) =>
    String(s || '')
      .split(/[,\s]+/)
      .map((x) => x.trim())
      .filter(Boolean)
      .map((x) => (Number.isNaN(Number(x)) ? x : Number(x)))

  const packages = String(values.packages || '')
    .split('\n')
    .map((s: string) => s.trim())
    .filter(Boolean)

  const base = prev && typeof prev === 'object' ? structuredClone(prev) : {}
  base.version = base.version || '5.0'
  base.global = {
    ...(base.global || {}),
    log_level: values.log_level,
    timezone: values.timezone,
    ntp_servers: parseList(values.ntp_servers),
    dashboard: {
      enable: values.dashboard_enable,
      host: values.dashboard_host,
      port: values.dashboard_port,
    },
  }
  base.accounts = base.accounts || {}
  const accId = Object.keys(base.accounts)[0] || 'acc_primary'
  base.accounts[accId] = {
    ...(base.accounts[accId] || {}),
    platform: values.platform,
    credentials: {
      ...((base.accounts[accId] || {}).credentials || {}),
      mobile: values.mobile,
      password: values.password,
    },
    target: {
      event_url: values.event_url,
      priorities: {
        date: parseList(values.date_priorities),
        session: parseList(values.session_priorities),
        price_range: base.accounts[accId]?.target?.priorities?.price_range || 'lowest_to_highest',
      },
      tickets: values.tickets,
      viewers: parseList(values.viewers),
    },
    proxy: {
      type: values.proxy_type,
      addr: values.proxy_addr,
      rotate_interval: base.accounts[accId]?.proxy?.rotate_interval || '300s',
    },
  }
  base.strategy = {
    ...(base.strategy || {}),
    auto_strike: values.auto_strike,
    strike_time: values.strike_time,
    ai_enabled: values.ai_enabled,
    max_retries: values.max_retries,
  }
  base.dependencies = {
    ...(base.dependencies || {}),
    auto_install: values.auto_install,
    packages,
  }
  base.backend = values.backend
  base.mobile = {
    ...(base.mobile || {}),
    adb: values.adb_path,
    devices: String(values.devices || '')
      .split(/[,\s]+/)
      .map((s) => s.trim())
      .filter(Boolean),
    serial: values.serial,
    package: values.pkg,
    sale_time: values.mobile_sale_time,
    lead_ms: values.lead_ms,
    ntp_enable: values.ntp_enable,
    ntp_servers: parseList(values.mobile_ntp_servers),
    skip_tier: values.skip_tier,
    skip_attendee: values.skip_attendee,
    auto_submit: values.auto_submit,
    max_attempts: values.max_attempts,
    attempt_interval: values.attempt_interval,
    submit_max_tries: values.submit_max_tries,
    submit_verify_seconds: values.submit_verify_seconds,
    monitor_interval: values.monitor_interval,
    preheat_seconds: values.preheat_seconds,
    vision: { ...((base.mobile || {}).vision || {}), enabled: values.vision_enabled },
    session_priority: values.session_priority || [],
    tier_priority: values.tier_priority || [],
    attendee_priority: values.attendee_priority || [],
    notify: {
      enable: values.notify_enable !== false,
      sound: values.notify_sound !== false,
      webhook: {
        enable: !!values.notify_webhook_enable,
        type: values.notify_webhook_type || 'wecom',
        url: String(values.notify_webhook_url || '').trim(),
      },
    },
  }
  return base
}

export default function ConfigPage() {
  const { message } = App.useApp()
  const [form] = Form.useForm()
  const [loading, setLoading] = useState(false)
  const [raw, setRaw] = useState<any>(null)
  const [linkUrl, setLinkUrl] = useState('')
  const [optionBusy, setOptionBusy] = useState('')
  const [options, setOptions] = useState<any>(null)
  const [depBusy, setDepBusy] = useState(false)
  const [timeBusy, setTimeBusy] = useState(false)
  const [timeInfo, setTimeInfo] = useState<any>(null)
  const [envBusy, setEnvBusy] = useState(false)
  const [envInfo, setEnvInfo] = useState<any>(null)
  const [notifyBusy, setNotifyBusy] = useState(false)
  const [cleanBusy, setCleanBusy] = useState(false)

  const onTestNotify = async () => {
    const values = form.getFieldsValue(true)
    setNotifyBusy(true)
    try {
      const res = await testNotify({
        enable: values.notify_enable !== false,
        sound: values.notify_sound !== false,
        webhook: {
          enable: !!values.notify_webhook_enable,
          type: values.notify_webhook_type || 'wecom',
          url: String(values.notify_webhook_url || '').trim(),
        },
      })
      if (res?.ok) {
        message.success(res.message || '通知已发出，看到/听到就说明配好了')
      } else {
        message.error(res?.error || '通知没发出去')
      }
    } catch (e: any) {
      message.error(e?.response?.data?.error || e?.message || '测试失败')
    } finally {
      setNotifyBusy(false)
    }
  }

  const onCleanLogs = async () => {
    setCleanBusy(true)
    try {
      const res = await cleanLogs(7)
      message.success(
        res?.deleted
          ? `已清理 ${res.deleted} 个 7 天前的旧文件，释放 ${Math.round((res.freed_bytes || 0) / 1024)} KB`
          : '没有需要清理的旧文件',
      )
    } catch (e: any) {
      message.error(e?.response?.data?.error || e?.message || '清理失败')
    } finally {
      setCleanBusy(false)
    }
  }

  const applyOptions = (res: any) => {
    setOptions(res || null)
    if (!res?.ok) {
      message.error(res?.error || '没有取到候选选项')
      return
    }
    message.success(
      `候选：场次 ${res.sessions?.length || 0} / 票档 ${res.tiers?.length || 0} / 观演人 ${res.attendees?.length || 0}`,
    )
  }

  const runOptionTask = async (kind: string, task: () => Promise<any>) => {
    setOptionBusy(kind)
    try {
      applyOptions(await task())
    } catch (e: any) {
      message.error(e?.response?.data?.error || e?.message || '获取候选失败')
    } finally {
      setOptionBusy('')
    }
  }

  const addPriority = (field: string, value: string) => {
    if (!value) return
    const current: string[] = form.getFieldValue(field) || []
    if (current.includes(value)) return
    form.setFieldValue(field, [...current, value])
  }

  const load = async () => {
    setLoading(true)
    try {
      const cfg = await getConfig()
      setRaw(cfg)
      form.setFieldsValue(flattenForForm(cfg))
      message.success('设置已加载')
    } catch (e: any) {
      message.error(e?.message || '加载失败')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load()
  }, [])

  const onSave = async () => {
    try {
      const values = await form.validateFields()
      const cfg = buildConfigFromForm(values, raw)
      setLoading(true)
      const res = await saveConfig(cfg)
      setRaw(cfg)
      message.success(res?.message || '已保存')
    } catch (e: any) {
      if (e?.errorFields) return
      message.error(e?.response?.data?.message || e?.message || '保存失败')
    } finally {
      setLoading(false)
    }
  }

  const onDownload = async () => {
    const values = form.getFieldsValue(true)
    const cfg = buildConfigFromForm(values, raw)
    const blob = new Blob([JSON.stringify(cfg, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = 'config.json'
    a.click()
    URL.revokeObjectURL(url)
    message.success('已导出 config.json')
  }

  const onDeps = async () => {
    const packages = String(form.getFieldValue('packages') || '')
      .split('\n')
      .map((s) => s.trim())
      .filter(Boolean)
    if (!packages.length) {
      message.warning('依赖列表为空')
      return
    }
    setDepBusy(true)
    try {
      const res = await installDependencies(packages)
      message.success(`依赖任务 ${res?.task_id || '已启动'}，进度见「开始抢票」页日志`)
    } catch (e: any) {
      message.error(e?.response?.data?.message || e?.message || '依赖安装任务失败')
    } finally {
      setDepBusy(false)
    }
  }

  const onSyncTime = async () => {
    setTimeBusy(true)
    try {
      const res = await syncTime()
      setTimeInfo(res)
      if (res?.ok) {
        message.success(res.offset_text || '校时完成')
      } else {
        message.warning(res?.error || '校时失败，将按本机时间运行')
      }
    } catch (e: any) {
      message.error(e?.response?.data?.error || e?.message || '校时失败')
    } finally {
      setTimeBusy(false)
    }
  }

  const onEnvCheck = async () => {
    setEnvBusy(true)
    try {
      const res = await checkEnv()
      setEnvInfo(res)
      if (res?.ok) {
        message.success('全部就绪，可以开抢了')
      } else {
        message.warning(`还有 ${res?.failed?.length || 0} 项没准备好`)
      }
    } catch (e: any) {
      message.error(e?.response?.data?.error || e?.message || '检查失败')
    } finally {
      setEnvBusy(false)
    }
  }

  return (
    <>
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 12 }}
        message="三步就能开始：填演出和时间 → 检查手机 → 去「开始抢票」点按钮"
        description="下面大部分选项可以不填。第一次用建议先点「检查手机和设置」，它会逐项告诉你哪里还没准备好。"
      />

      <Space style={{ marginBottom: 10 }} wrap>
        <Button icon={<ThunderboltOutlined />} loading={envBusy} onClick={onEnvCheck}>
          检查手机和设置
        </Button>
        <span className="muted">
          {envInfo
            ? envInfo.ok
              ? `全部就绪（${envInfo.checked_at}）`
              : `还有 ${envInfo.failed?.length || 0} 项待处理`
            : '开始前先点一下，逐项检查手机、时间、开售时间'}
        </span>
      </Space>

      {envInfo?.items?.length > 0 && (
        <div className="env-list">
          {envInfo.items.map((item: any) => (
            <div className="env-item" key={item.key}>
              {item.ok ? (
                <CheckCircleFilled style={{ color: '#52c41a' }} />
              ) : (
                <CloseCircleFilled style={{ color: '#ff4d4f' }} />
              )}
              <span className="env-label">{item.label}</span>
              <span className="muted">{item.value}</span>
              {!item.ok && item.hint && <div className="env-hint">{item.hint}</div>}
            </div>
          ))}
        </div>
      )}

      <Form form={form} layout="vertical" disabled={loading} className="cfg-form">
        <Collapse
          ghost
          className="cfg-collapse"
          defaultActiveKey={['step1', 'step3']}
          items={[
            {
              key: 'step1',
              label: '① 抢哪一场（必填）',
              children: (
                <Row gutter={12}>
                  <Col xs={24}>
                    <Form.Item
                      name="event_url"
                      label="演出链接"
                      extra="可以直接粘贴大麦的整段分享口令，会自动抽出链接"
                      rules={[{ required: true, message: '请填演出链接' }]}
                    >
                      <Input
                        placeholder="https://detail.damai.cn/item.htm?id=... 或整段分享口令"
                        onPaste={(e) => {
                          const text = e.clipboardData.getData('text') || ''
                          const hit = text.match(/https?:\/\/[^\s\u4e00-\u9fff"'<>]+/)
                          if (hit && hit[0] !== text.trim()) {
                            e.preventDefault()
                            form.setFieldValue('event_url', hit[0].replace(/[，。、,;)）】」》]+$/, ''))
                            message.success('已从分享口令里提取出链接')
                          }
                        }}
                      />
                    </Form.Item>
                  </Col>
                  <Col xs={24} md={12}>
                    <Form.Item
                      name="mobile_sale_time"
                      label="开售时间"
                      extra="格式 2026-12-31 20:00。留空会临时读页面倒计时，不够稳，建议填好"
                      rules={[
                        {
                          validator: (_, value) => {
                            if (!value) return Promise.resolve()
                            const stamp = parseSaleStamp(String(value))
                            if (stamp && stamp < Date.now() - 60_000) {
                              return Promise.reject(
                                new Error('这个时间已经过去了，请填还没到的开售时间（万一填错会空等一场）'),
                              )
                            }
                            return Promise.resolve()
                          },
                        },
                      ]}
                    >
                      <Input
                        placeholder="2026-12-31 20:00"
                        addonAfter={
                          <Button
                            type="link"
                            size="small"
                            loading={optionBusy === 'saletime'}
                            onClick={async () => {
                              setOptionBusy('saletime')
                              try {
                                const res = await detectSaleTime()
                                if (res?.ok && res.sale_time) {
                                  form.setFieldValue('mobile_sale_time', res.sale_time)
                                  message.success(`已识别：${res.sale_time}（${res.source}）`)
                                } else {
                                  message.warning(res?.error || '没识别到开售时间')
                                }
                              } catch (e: any) {
                                message.error(e?.response?.data?.error || e?.message || '识别失败')
                              } finally {
                                setOptionBusy('')
                              }
                            }}
                          >
                            从手机识别
                          </Button>
                        }
                      />
                    </Form.Item>
                  </Col>
                  <Col xs={12} md={12}>
                    <Form.Item
                      name="auto_submit"
                      label="到点自动提交订单"
                      valuePropName="checked"
                      extra="提交后停在支付页，付款永远由你自己点"
                    >
                      <Switch />
                    </Form.Item>
                  </Col>
                </Row>
              ),
            },
            {
              key: 'step2',
              label: '② 要哪一天 / 哪一档（可不填，不填就取页面第一个能买的）',
              children: (
                <>
                  <Row gutter={12}>
                    <Col xs={24} md={8}>
                      <Form.Item
                        name="session_priority"
                        label="想去的场次"
                        extra="按顺序尝试，如 2027-01-01 19:30"
                      >
                        <Select mode="tags" placeholder="点下面候选加入" tokenSeparators={[',', '，']} />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={8}>
                      <Form.Item name="tier_priority" label="想要的票价" extra="按顺序尝试，如 680, 480">
                        <Select mode="tags" placeholder="如 680, 480" tokenSeparators={[',', '，']} />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={8}>
                      <Form.Item name="attendee_priority" label="观演人" extra="按姓名匹配，可留空">
                        <Select mode="tags" placeholder="如 张三" tokenSeparators={[',', '，']} />
                      </Form.Item>
                    </Col>
                  </Row>
                  <Space wrap style={{ marginBottom: 8 }}>
                    <Input
                      value={linkUrl}
                      onChange={(e) => setLinkUrl(e.target.value)}
                      placeholder="贴大麦链接自动列出场次和票价"
                      style={{ width: 300 }}
                    />
                    <Button
                      icon={<LinkOutlined />}
                      loading={optionBusy === 'link'}
                      onClick={() => {
                        if (!linkUrl.trim()) {
                          message.warning('请先填大麦链接')
                          return
                        }
                        runOptionTask('link', () => parseLinkOptions(linkUrl.trim()))
                      }}
                    >
                      从链接获取
                    </Button>
                    <Button
                      icon={<ScanOutlined />}
                      loading={optionBusy === 'scan'}
                      onClick={() => runOptionTask('scan', () => scanOptions(false))}
                    >
                      从手机当前页面获取
                    </Button>
                    <Button
                      loading={optionBusy === 'scan-attendee'}
                      onClick={() => runOptionTask('scan-attendee', () => scanOptions(true))}
                    >
                      连观演人一起取（会进到订单页）
                    </Button>
                  </Space>
                  {options && (
                    <div>
                      {!options.ok && (
                        <Alert
                          type="warning"
                          showIcon
                          message={options.error}
                          description={
                            <div style={{ whiteSpace: 'pre-line' }}>
                              {options.hint}
                              {options.canonical_url ? (
                                <div style={{ marginTop: 4 }}>
                                  官方详情页：<a href={options.canonical_url} target="_blank" rel="noreferrer">{options.canonical_url}</a>
                                </div>
                              ) : null}
                            </div>
                          }
                          style={{ marginBottom: 8 }}
                        />
                      )}
                      {options.ok && (
                        <>
                          {options.note && <p className="hint">{options.note}</p>}
                          <p className="hint">点一下候选就会按顺序加进上面的优先级</p>
                          <Space wrap style={{ marginBottom: 6 }}>
                            {(options.sessions || []).map((s: any) => {
                              const usable = !!(s.date && s.time)
                              const value = usable ? `${s.date} ${s.time}` : `第${s.pos}场`
                              return (
                                <Tag
                                  key={`s${s.index}`}
                                  color={s.sold_out ? 'red' : 'blue'}
                                  style={{ cursor: 'pointer' }}
                                  onClick={() => addPriority('session_priority', value)}
                                  title={usable ? value : `预约页读不到日期，按屏幕顺序记为「${value}」`}
                                >
                                  {s.crop && (
                                    <img
                                      src={s.crop}
                                      alt={s.text}
                                      style={{ height: 18, marginRight: 4, verticalAlign: 'middle', borderRadius: 3 }}
                                    />
                                  )}
                                  {s.text}
                                  {s.sold_out ? '（售罄）' : ''}
                                </Tag>
                              )
                            })}
                          </Space>
                          <Space wrap style={{ marginBottom: 6 }}>
                            {(options.tiers || []).map((t: any) => {
                              const value = t.price != null ? String(t.price) : `第${t.pos}档`
                              return (
                                <Tag
                                  key={`t${t.index}`}
                                  color="orange"
                                  style={{ cursor: 'pointer' }}
                                  onClick={() => addPriority('tier_priority', value)}
                                  title={t.price != null ? value : `预约页读不到价格，按屏幕顺序记为「${value}」`}
                                >
                                  {t.crop && (
                                    <img
                                      src={t.crop}
                                      alt={t.text}
                                      style={{ height: 18, marginRight: 4, verticalAlign: 'middle', borderRadius: 3 }}
                                    />
                                  )}
                                  {t.text}
                                </Tag>
                              )
                            })}
                          </Space>
                          <Space wrap>
                            {(options.attendees || []).map((a: any) => (
                              <Tag
                                key={`a${a.name}`}
                                color="green"
                                style={{ cursor: 'pointer' }}
                                onClick={() => addPriority('attendee_priority', a.name)}
                              >
                                {a.name}
                              </Tag>
                            ))}
                          </Space>
                          {(options.warnings || []).length > 0 && (
                            <p className="hint" style={{ marginTop: 6, marginBottom: 0 }}>
                              {options.warnings.join('；')}
                            </p>
                          )}
                        </>
                      )}
                    </div>
                  )}
                </>
              ),
            },
            {
              key: 'step3',
              label: '③ 用哪台手机（一般不用改）',
              children: (
                <>
                  <p className="hint">
                    手机用数据线连电脑、打开「USB 调试」，并在手机上点「允许」。开始前请把手机停在大麦目标演出的详情页。
                  </p>
                  <Row gutter={12}>
                    <Col xs={24} md={12}>
                      <Form.Item
                        name="adb_path"
                        label="adb 程序位置"
                        extra="一般留 adb 即可；没装过就下载 platform-tools 解压，填成 X:/platform-tools/adb.exe"
                      >
                        <Input placeholder="adb 或 D:/platform-tools/adb.exe" />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={12}>
                      <Form.Item name="serial" label="设备编号" extra="只连一台手机时留空">
                        <Input placeholder="留空自动选第一台" />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={12}>
                      <Form.Item name="devices" label="模拟器地址" extra="真机不用填；MuMu 常见 127.0.0.1:16384">
                        <Input placeholder="127.0.0.1:16384" />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={12}>
                      <Form.Item name="pkg" label="大麦 App 包名" extra="默认 cn.damai，不用改">
                        <Input placeholder="cn.damai" />
                      </Form.Item>
                    </Col>
                    <Col xs={12} md={6}>
                      <Form.Item
                        name="skip_tier"
                        label="已提前选好票档"
                        valuePropName="checked"
                        extra="票档已预选则跳过点击"
                      >
                        <Switch size="small" />
                      </Form.Item>
                    </Col>
                    <Col xs={12} md={6}>
                      <Form.Item
                        name="skip_attendee"
                        label="已提前选好观演人"
                        valuePropName="checked"
                      >
                        <Switch size="small" />
                      </Form.Item>
                    </Col>
                    <Col xs={12} md={6}>
                      <Form.Item name="vision_enabled" label="用截图认按钮" valuePropName="checked">
                        <Switch size="small" />
                      </Form.Item>
                    </Col>
                  </Row>
                </>
              ),
            },
            {
              key: 'step4',
              label: '④ 时间校准（决定抢得准不准）',
              children: (
                <>
                  <p className="hint">
                    电脑时钟和服务器差 1 秒，就等于整体晚 1 秒。开启后开抢前会自动联网对时，并按
                    「1 小时外 10 分钟一次 → 10 分钟内 1 分钟一次 → 1 分钟内 10 秒一次 → 最后 10 秒每秒一次」刷新，日志里能看到每一次。
                  </p>
                  <Row gutter={12}>
                    <Col xs={12} md={6}>
                      <Form.Item name="ntp_enable" label="自动联网对时" valuePropName="checked">
                        <Switch size="small" />
                      </Form.Item>
                    </Col>
                    <Col xs={12} md={6}>
                      <Form.Item
                        name="lead_ms"
                        label="提前出手（毫秒）"
                        extra="默认 250，点太早会点到还没开售的按钮"
                      >
                        <InputNumber min={0} max={5000} step={50} style={{ width: '100%' }} />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={12}>
                      <Form.Item name="mobile_ntp_servers" label="校时服务器" extra="留空用阿里/腾讯等公共服务器">
                        <Input placeholder="ntp.aliyun.com,ntp.tencent.com" />
                      </Form.Item>
                    </Col>
                  </Row>
                  <Space wrap>
                    <Button icon={<ThunderboltOutlined />} loading={timeBusy} onClick={onSyncTime}>
                      立即校时
                    </Button>
                    {timeInfo && (
                      <span className="muted">
                        {timeInfo.ok
                          ? `${timeInfo.offset_text} · 来源 ${timeInfo.source} · 往返 ${timeInfo.delay_ms}ms`
                          : `校时失败：${timeInfo.error}`}
                      </span>
                    )}
                  </Space>
                </>
              ),
            },
            {
              key: 'notify',
              label: '⑤ 抢到后通知我（可选）',
              children: (
                <>
                  <p className="hint">
                    抢到票、遇到验证码或这轮没抢到时，电脑响一声提醒你；想推到手机就填一个群机器人地址。
                    通知只在结果出来时发一次，抢的过程中不会打扰。
                  </p>
                  <Row gutter={12}>
                    <Col xs={12} md={6}>
                      <Form.Item name="notify_enable" label="开启结果通知" valuePropName="checked">
                        <Switch size="small" />
                      </Form.Item>
                    </Col>
                    <Col xs={12} md={6}>
                      <Form.Item name="notify_sound" label="电脑响提示音" valuePropName="checked">
                        <Switch size="small" />
                      </Form.Item>
                    </Col>
                    <Col xs={12} md={6}>
                      <Form.Item name="notify_webhook_enable" label="推送到手机" valuePropName="checked">
                        <Switch size="small" />
                      </Form.Item>
                    </Col>
                    <Col xs={12} md={6}>
                      <Form.Item name="notify_webhook_type" label="推送渠道">
                        <Select
                          options={[
                            { value: 'wecom', label: '企业微信群机器人' },
                            { value: 'dingtalk', label: '钉钉群机器人' },
                            { value: 'serverchan', label: 'Server酱（微信）' },
                            { value: 'bark', label: 'Bark（iPhone）' },
                            { value: 'custom', label: '自定义 POST' },
                          ]}
                        />
                      </Form.Item>
                    </Col>
                    <Col xs={24}>
                      <Form.Item
                        name="notify_webhook_url"
                        label="推送地址"
                        extra="企业微信：群设置 → 群机器人 → 添加后复制 Webhook 地址；Server酱/Bark 填对应接口地址"
                      >
                        <Input placeholder="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=..." />
                      </Form.Item>
                    </Col>
                  </Row>
                  <Space wrap>
                    <Button icon={<BellOutlined />} loading={notifyBusy} onClick={onTestNotify}>
                      试一下通知
                    </Button>
                    <span className="muted">会立刻响一声；开了推送的话手机上也会收到一条测试消息</span>
                  </Space>
                </>
              ),
            },
            {
              key: 'advanced',
              label: '⑥ 高级设置（不懂就跳过）',
              children: (
                <>
                  <p className="hint">以下都是可选细节，保持默认即可正常抢票。</p>
                  <Row gutter={12}>
                    <Col xs={24} md={8}>
                      <Form.Item name="backend" label="抢票方式">
                        <Select
                          options={[
                            { value: 'mobile', label: '手机抢票（推荐）' },
                            { value: 'mock', label: '模拟演练（不出票）' },
                          ]}
                        />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={8}>
                      <Form.Item name="max_attempts" label="最多尝试次数">
                        <InputNumber min={1} max={5000} style={{ width: '100%' }} />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={8}>
                      <Form.Item name="attempt_interval" label="每次尝试间隔（秒）">
                        <InputNumber min={0.05} max={2} step={0.05} style={{ width: '100%' }} />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={8}>
                      <Form.Item
                        name="submit_max_tries"
                        label="提交最多重试次数"
                        tooltip="订单页点「立即提交」几轮还没进支付页就停手；调大能多试几次，但连点太多容易触发滑块验证"
                      >
                        <InputNumber min={1} max={8} style={{ width: '100%' }} />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={8}>
                      <Form.Item
                        name="submit_verify_seconds"
                        label="提交后确认时长（秒）"
                        tooltip="点完提交后等多久确认是否真的进了支付页；网络慢可以调大"
                      >
                        <InputNumber min={0.3} max={10} step={0.1} style={{ width: '100%' }} />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={8}>
                      <Form.Item
                        name="monitor_interval"
                        label="盯回流票刷新间隔（秒）"
                        tooltip="盯「售罄变可买」时多久看一次按钮；0.4 秒左右比较稳，太小会浪费性能"
                      >
                        <InputNumber min={0.2} max={3} step={0.1} style={{ width: '100%' }} />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={8}>
                      <Form.Item
                        name="preheat_seconds"
                        label="开售前预热（秒）"
                        tooltip="开售前多少秒抓一次界面、记住购买按钮位置；调大更稳，调小更省"
                      >
                        <InputNumber min={5} max={180} step={5} style={{ width: '100%' }} />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={8}>
                      <Form.Item name="platform" label="平台">
                        <Select
                          options={[
                            { value: 'damai', label: '大麦' },
                            { value: 'taopiaopiao', label: '淘票票' },
                            { value: 'binwandao', label: '缤玩岛' },
                          ]}
                        />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={8}>
                      <Form.Item name="mobile" label="手机号（旧版账号模式，可留空）">
                        <Input placeholder="13800000000" />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={8}>
                      <Form.Item name="password" label="密码（旧版账号模式，可留空）">
                        <Input.Password placeholder="登录密码" />
                      </Form.Item>
                    </Col>
                    <Col xs={12} md={6}>
                      <Form.Item name="tickets" label="票数">
                        <InputNumber min={1} max={6} style={{ width: '100%' }} />
                      </Form.Item>
                    </Col>
                    <Col xs={12} md={6}>
                      <Form.Item name="viewers" label="观演人序号">
                        <Input placeholder="0,1" />
                      </Form.Item>
                    </Col>
                    <Col xs={12} md={6}>
                      <Form.Item name="auto_strike" label="自动开抢" valuePropName="checked">
                        <Switch size="small" />
                      </Form.Item>
                    </Col>
                    <Col xs={12} md={6}>
                      <Form.Item name="ai_enabled" label="启用 AI 识别" valuePropName="checked">
                        <Switch size="small" />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={8}>
                      <Form.Item name="date_priorities" label="日期优先级（旧字段）">
                        <Input placeholder="1,2" />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={8}>
                      <Form.Item name="session_priorities" label="场次优先级（旧字段）">
                        <Input placeholder="1" />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={8}>
                      <Form.Item name="strike_time" label="开抢时间（旧字段）">
                        <Input placeholder="2026-06-30T20:00:00" />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={8}>
                      <Form.Item name="max_retries" label="最大重试">
                        <InputNumber min={0} style={{ width: '100%' }} />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={8}>
                      <Form.Item name="proxy_type" label="代理类型">
                        <Select
                          options={[
                            { value: 'direct', label: '直连' },
                            { value: 'http', label: 'HTTP' },
                            { value: 'socks5', label: 'SOCKS5' },
                          ]}
                        />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={8}>
                      <Form.Item name="proxy_addr" label="代理地址">
                        <Input placeholder="user:pass@host:port" />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={8}>
                      <Form.Item name="log_level" label="日志级别">
                        <Select
                          options={['DEBUG', 'INFO', 'WARNING', 'ERROR'].map((v) => ({ value: v, label: v }))}
                        />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={8}>
                      <Form.Item name="timezone" label="时区">
                        <Input />
                      </Form.Item>
                    </Col>
                    <Col xs={24} md={8}>
                      <Form.Item name="ntp_servers" label="系统级 NTP 服务器" extra="留空则用上面④的配置">
                        <Input placeholder="time.google.com,ntp.aliyun.com" />
                      </Form.Item>
                    </Col>
                    <Col xs={12} md={6}>
                      <Form.Item name="dashboard_enable" label="启用网页面板" valuePropName="checked">
                        <Switch size="small" />
                      </Form.Item>
                    </Col>
                    <Col xs={12} md={6}>
                      <Form.Item name="dashboard_host" label="面板监听地址">
                        <Input placeholder="127.0.0.1" />
                      </Form.Item>
                    </Col>
                    <Col xs={12} md={6}>
                      <Form.Item name="dashboard_port" label="面板端口">
                        <InputNumber style={{ width: '100%' }} min={1} max={65535} />
                      </Form.Item>
                    </Col>
                    <Col xs={12} md={6}>
                      <Form.Item name="auto_install" label="依赖自动安装" valuePropName="checked">
                        <Switch size="small" />
                      </Form.Item>
                    </Col>
                    <Col xs={24}>
                      <Form.Item name="packages" label="依赖包列表（每行一个）">
                        <Input.TextArea rows={3} placeholder={'ultralytics\nhttpx'} />
                      </Form.Item>
                    </Col>
                    <Col xs={24}>
                      <Space wrap>
                        <Button icon={<CloudDownloadOutlined />} onClick={onDeps} loading={depBusy}>
                          运行依赖任务
                        </Button>
                        <Button icon={<DeleteOutlined />} onClick={onCleanLogs} loading={cleanBusy}>
                          清理 7 天前的截图和日志
                        </Button>
                        <span className="muted">真实 pip / CUDA 安装：python tools/install_deps.py</span>
                      </Space>
                    </Col>
                  </Row>
                </>
              ),
            },
          ]}
        />

        <div className="cfg-actions">
          <Button type="primary" icon={<SaveOutlined />} onClick={onSave} loading={loading}>
            保存
          </Button>
          <Button icon={<ReloadOutlined />} onClick={load}>
            重新加载
          </Button>
          <Button icon={<DownloadOutlined />} onClick={onDownload}>
            导出 JSON
          </Button>
        </div>
      </Form>
    </>
  )
}
