import { Card, Descriptions, Space, Tag, Typography } from 'antd'
import { GithubOutlined, LinkOutlined, MailOutlined } from '@ant-design/icons'

const { Paragraph, Text } = Typography

const GITEE = 'https://gitee.com/henryyyu/damai-ticket-helper'
const GITHUB = 'https://github.com/t36204651-tech/damaihelper'

export default function AboutPage() {
  return (
    <>
      <Card className="panel" style={{ marginBottom: 14 }}>
        <Space direction="vertical" size={10} style={{ width: '100%' }}>
          <Space wrap align="center">
            <Typography.Title level={4} style={{ margin: 0 }}>
              大麦抢票助手
            </Typography.Title>
            <Tag color="orange">初期实验</Tag>
            <Tag>半自动 · 手机 ADB</Tag>
          </Space>
          <Paragraph className="muted" style={{ margin: 0 }}>
            一个用来研究「手机端自动化能走到哪」的实验项目：只通过 ADB 读界面、点坐标，
            不注入、不改包、不绕验证码，抢到票后停在支付页，付款始终由人完成。
          </Paragraph>
        </Space>
      </Card>

      <Card className="panel" title="关于作者" style={{ marginBottom: 14 }}>
        <Descriptions column={1} size="small" colon={false}>
          <Descriptions.Item label="作者">
            <Text strong style={{ fontSize: 15 }}>
              疯狂赛车手
            </Text>
            <Text className="muted" style={{ marginLeft: 8 }}>
              Gitee @henryyyu
            </Text>
          </Descriptions.Item>
          <Descriptions.Item label="分工">
            界面与流程设计、真机联调、参数调优；识别与点击逻辑在他们之上做工程化封装
          </Descriptions.Item>
          <Descriptions.Item label="怎么找到我">
            <Space wrap>
              <a href="mailto:3239967044@qq.com">
                <MailOutlined /> 3239967044@qq.com
              </a>
              <a href={GITEE} target="_blank" rel="noreferrer">
                <LinkOutlined /> Gitee 主页
              </a>
              <a href={GITHUB} target="_blank" rel="noreferrer">
                <GithubOutlined /> GitHub 仓库
              </a>
              <a href={`${GITEE}/issues`} target="_blank" rel="noreferrer">
                <MailOutlined /> 提 Issue / 建议
              </a>
            </Space>
          </Descriptions.Item>
        </Descriptions>
      </Card>

      <Card className="panel" title="这个项目怎么用" style={{ marginBottom: 14 }}>
        <Paragraph style={{ marginBottom: 6 }}>
          三步：手机连上电脑并打开 USB 调试 → 双击一键运行脚本 → 浏览器打开
          <Text code>127.0.0.1:8765</Text>，在「设置」里填演出和时间，回「开始抢票」。
        </Paragraph>
        <Paragraph className="muted" style={{ margin: 0 }}>
          需要反复试的参数放在「自定义」页；界面不熟就先看首页的三步引导。
        </Paragraph>
      </Card>

      <Card className="panel" title="免责与致谢" style={{ marginBottom: 14 }}>
        <Paragraph style={{ marginBottom: 8 }}>
          本项目仅供个人学习与自动化技术研究。任何自动化操作都可能违反平台规则、导致订单取消或账号受限，
          请自行评估风险；请勿用于代抢、倒卖等用途。脚本不含自动付款逻辑。
        </Paragraph>
        <Paragraph className="muted" style={{ margin: 0 }}>
          早期思路与部分实现移植自 Gitee
          <a href={GITEE} target="_blank" rel="noreferrer" style={{ marginLeft: 4 }}>
            henryyyu/damai-ticket-helper
          </a>
          ；功能设计参考了
          <a href="https://github.com/mikumifa/biliTickerBuy" target="_blank" rel="noreferrer" style={{ marginLeft: 4 }}>
            biliTickerBuy
          </a>
          的工程化做法。协议：AGPL-3.0。
        </Paragraph>
      </Card>

      <div className="muted" style={{ fontSize: 12 }}>
        阶段：初期实验 · 欢迎提建议，问题描述里带上「机型 + 系统版本 + 卡在哪一步 + 日志片段」会更快定位。
      </div>
    </>
  )
}
