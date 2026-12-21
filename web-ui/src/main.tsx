import React from 'react'
import ReactDOM from 'react-dom/client'
import { ConfigProvider, App as AntApp, theme } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import App from './App'
import './styles.css'

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <ConfigProvider
      locale={zhCN}
      theme={{
        algorithm: theme.defaultAlgorithm,
        token: {
          colorPrimary: '#f5325b',
          colorInfo: '#1677ff',
          colorSuccess: '#18a957',
          colorWarning: '#f59e0b',
          colorError: '#e5484d',
          colorBgLayout: '#f6f7fb',
          colorText: '#1f2329',
          colorTextSecondary: '#5c6373',
          colorBorder: '#e8eaf0',
          borderRadius: 10,
          fontSize: 14,
          fontFamily:
            "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'PingFang SC', 'Microsoft YaHei', sans-serif",
        },
        components: {
          Card: { borderRadiusLG: 16, paddingLG: 18 },
          Button: { borderRadius: 10, controlHeight: 36, controlHeightLG: 44, fontWeight: 500 },
          Input: { borderRadius: 10, controlHeight: 36 },
          InputNumber: { borderRadius: 10, controlHeight: 36 },
          Select: { borderRadius: 10, controlHeight: 36 },
          Tag: { borderRadiusSM: 6 },
          Collapse: { headerPadding: '10px 0' },
          Steps: { iconSize: 28 },
        },
      }}
    >
      <AntApp>
        <App />
      </AntApp>
    </ConfigProvider>
  </React.StrictMode>,
)
