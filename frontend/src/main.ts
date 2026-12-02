import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'

import App from './App.vue'
import router from './router'
import i18n from './i18n'
import '@/assets/styles/main.css'

const app = createApp(App)

// 装配顺序：Pinia → Router → i18n → UI 库 → 挂载
// Element Plus 语言由 App.vue 的 <el-config-provider> 按当前 i18n locale 响应式下发
app.use(createPinia())
app.use(router)
app.use(i18n)
app.use(ElementPlus)

app.mount('#app')
