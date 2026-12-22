import { useEffect, useState } from 'react'
import { Alert, Button, Card, Col, Form, InputNumber, Row, Space, message } from 'antd'
import { ReloadOutlined, SaveOutlined, UndoOutlined, ThunderboltOutlined } from '@ant-design/icons'
import { getConfig, saveConfig } from '../api'

/**
 * 「自定义」模块：专门放"手速 / 耐性"这类需要反复试的参数。
 * 以后加新参数只要往 FIELDS 里加一行，表单与保存逻辑都不用动。
 */
type Field = {
  name: string
  label: string
  tip: string
  min: number
  max: number
  step?: number
  def: number
}

const FIELDS: Field[] = [
  {
    name: 'max_attempts',
    label: '最多尝试次数',
    tip: '一轮抢票最多试多少次，试完就停。太小会过早放弃。',
    min: 1,
    max: 5000,
    def: 600,
  },
  {
    name: 'attempt_interval',
    label: '每次尝试间隔（秒）',
    tip: '每轮之间额外等多久再点下一次。真机每轮本身就要 2~3 秒抓界面，这里只是追加间隔。',
    min: 0.05,
    max: 2,
    step: 0.05,
    def: 0.15,
  },
  {
    name: 'submit_max_tries',
    label: '提交最多重试次数',
    tip: '订单页点「立即提交」几轮还没进支付页就停手。调大能多试，但连点太多容易触发滑块验证。',
    min: 1,
    max: 8,
    def: 2,
  },
  {
    name: 'submit_verify_seconds',
    label: '提交后确认时长（秒）',
    tip: '点完提交后等多久确认是否真的进了支付页。网络慢可以调大。',
    min: 0.3,
    max: 10,
    step: 0.1,
    def: 1.2,
  },
  {
    name: 'monitor_interval',
    label: '盯回流票刷新间隔（秒）',
    tip: '盯「售罄变可买」时多久看一次按钮。0.4 秒左右比较稳，太小浪费性能。',
    min: 0.2,
    max: 3,
    step: 0.1,
    def: 0.4,
  },
  {
    name: 'preheat_seconds',
    label: '开售前预热（秒）',
    tip: '开售前多少秒抓一次界面、记住购买按钮位置。调大更稳，调小更省。',
    min: 5,
    max: 180,
    step: 5,
    def: 30,
  },
  {
    name: 'lead_ms',
    label: '提前出手（毫秒）',
    tip: '比开售时刻提前多少毫秒点下去。默认 250，点太早会点到还没开售的按钮。',
    min: 0,
    max: 5000,
    step: 50,
    def: 250,
  },
]

type Preset = 'safe' | 'standard' | 'fast'

const PRESETS: Record<Preset, { label: string; desc: string; values: Record<string, number> }> = {
  safe: {
    label: '保守',
    desc: '慢一点但更稳：提交只试 1 次，间隔加大',
    values: { submit_max_tries: 1, attempt_interval: 0.3, monitor_interval: 0.6, lead_ms: 200, preheat_seconds: 45 },
  },
  standard: {
    label: '标准',
    desc: '默认值，一般够用',
    values: {
      max_attempts: 600,
      attempt_interval: 0.15,
      submit_max_tries: 2,
      submit_verify_seconds: 1.2,
      monitor_interval: 0.4,
      preheat_seconds: 30,
      lead_ms: 250,
    },
  },
  fast: {
    label: '激进',
    desc: '抢得更急：多试几次、盯得更勤，但更容易撞滑块',
    values: { submit_max_tries: 4, attempt_interval: 0.05, monitor_interval: 0.3, lead_ms: 300, preheat_seconds: 60 },
  },
}

export default function CustomPage() {
  const [form] = Form.useForm()
  const [loading, setLoading] = useState(false)
  const [base, setBase] = useState<any>(null)
  const [dirty, setDirty] = useState(false)

  const load = async () => {
    setLoading(true)
    try {
      const cfg = await getConfig()
      const mob = cfg?.mobile || {}
      setBase(cfg || {})
      const values: Record<string, number> = {}
      for (const f of FIELDS) {
        values[f.name] = typeof mob[f.name] === 'number' ? mob[f.name] : f.def
      }
      form.setFieldsValue(values)
      setDirty(false)
    } catch (e: any) {
      message.error(e?.response?.data?.message || e?.message || '读取配置失败')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const onSave = async () => {
    let values: Record<string, number>
    try {
      values = await form.validateFields()
    } catch {
      message.warning('有参数不合法，检查一下再保存')
      return
    }
    setLoading(true)
    try {
      const cfg = base || (await getConfig())
      const next = { ...cfg, mobile: { ...(cfg.mobile || {}), ...values } }
      await saveConfig(next)
      setBase(next)
      setDirty(false)
      message.success('已保存，下次开始抢票就按这些参数跑')
    } catch (e: any) {
      message.error(e?.response?.data?.message || e?.message || '保存失败')
    } finally {
      setLoading(false)
    }
  }

  const applyPreset = (key: Preset) => {
    form.setFieldsValue(PRESETS[key].values)
    setDirty(true)
    message.info(`已填入「${PRESETS[key].label}」参数，记得点保存`)
  }

  const resetDefaults = () => {
    const values: Record<string, number> = {}
    for (const f of FIELDS) values[f.name] = f.def
    form.setFieldsValue(values)
    setDirty(true)
  }

  return (
    <>
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 14 }}
        message="这里只影响「手速」和「耐性」，不影响买哪一场哪一档"
        description="留默认值就能正常抢票。调参建议一次只改一项，抢完看日志再决定下一步；调试出来的新参数以后也会加到这里。"
      />

      <Card
        className="panel"
        title="抢票节奏"
        extra={
          <Space wrap>
            {(Object.keys(PRESETS) as Preset[]).map((key) => (
              <Button key={key} size="small" icon={<ThunderboltOutlined />} onClick={() => applyPreset(key)} title={PRESETS[key].desc}>
                {PRESETS[key].label}
              </Button>
            ))}
            <Button size="small" icon={<UndoOutlined />} onClick={resetDefaults}>
              恢复默认
            </Button>
          </Space>
        }
      >
        <Form form={form} layout="vertical" onValuesChange={() => setDirty(true)}>
          <Row gutter={12}>
            {FIELDS.map((field) => (
              <Col xs={24} md={12} lg={8} key={field.name}>
                <Form.Item name={field.name} label={field.label} tooltip={field.tip} extra={field.tip}>
                  <InputNumber min={field.min} max={field.max} step={field.step || 1} style={{ width: '100%' }} />
                </Form.Item>
              </Col>
            ))}
          </Row>
        </Form>

        <Space wrap>
          <Button type="primary" icon={<SaveOutlined />} loading={loading} onClick={onSave}>
            保存
          </Button>
          <Button icon={<ReloadOutlined />} loading={loading} onClick={load}>
            重新加载
          </Button>
          <span className="muted">{dirty ? '有未保存的修改' : '已保存'}</span>
        </Space>
      </Card>
    </>
  )
}
