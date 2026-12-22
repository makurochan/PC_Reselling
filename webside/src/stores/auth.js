import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { authApi } from '@/api'
import * as authStorage from '@/utils/authStorage'

export const useAuthStore = defineStore('auth', () => {
  const user = ref(authStorage.getUser())
  const isAdmin = computed(() => Boolean(user.value?.is_admin))
  const displayName = computed(() => user.value?.display_name || user.value?.username || '')

  function setUser(u) {
    authStorage.setUser(u)
    user.value = u
  }

  // 账号密码登录与门户单点登录的唯一入口：后端两条路回的都是 { token, user }（auth.issue_login）
  function enter(res) {
    authStorage.setToken(res.token)
    setUser(res.user)
    return res.user
  }

  async function login(username, password) {
    return enter(await authApi.login({ username, password }))
  }

  // localStorage 里那份是登录那一刻的快照，令牌又永不过期：管理员后来改了他的名字、
  // 提降了管理员，不重新问一次的话界面会一直停在老样子。进主框架时调一次
  async function refresh() {
    try {
      setUser(await authApi.me())
    } catch { /* 401 由 http.js 统一处理 */ }
  }

  // 能不能改这件货的归属人：没有归属人、归属人是自己、或者是自己把归属改成了现在这个人。
  // 传的是上次保存的值（不是表单里正在改的）。只管界面上锁不锁，真正的校验在后端 people.owner_change
  function canChangeOwner(ownerId, setBy) {
    const me = user.value?.id
    return !ownerId || ownerId === me || setBy === me
  }

  function logout() {
    authStorage.clearAuth()
    user.value = null
    window.location.hash = '#/login'
  }

  return { user, isAdmin, displayName, enter, login, refresh, setUser, canChangeOwner, logout }
})
