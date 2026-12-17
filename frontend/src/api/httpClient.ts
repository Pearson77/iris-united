// Axios-клиент модулей sender-service использует общий координатор обновления сессии.
import axios, { type AxiosError, type InternalAxiosRequestConfig } from 'axios'
import { httpErrorMessage, shouldShowServerErrorPage } from './errors'
import { redirectToLogin, redirectToServerError, refreshSession } from './session'

const baseURL = import.meta.env.VITE_SENDER_API_BASE_URL || '/api/sender'

const api = axios.create({
  baseURL,
  withCredentials: true,
})

api.interceptors.response.use(
  (response) => response,
  async (error: AxiosError) => {
    const config = error.config as (InternalAxiosRequestConfig & { _retried?: boolean }) | undefined
    if (error.response?.status === 401 && config && !config._retried && !config.url?.includes('/api/users/')) {
      const refreshed = await refreshSession()
      if (refreshed) {
        config._retried = true
        return api.request(config)
      }
      redirectToLogin()
    }
    const method = config?.method
    if (
      shouldShowServerErrorPage(error.response?.status, method) ||
      (error.code === 'ERR_NETWORK' && (method ?? 'get').toLowerCase() === 'get')
    ) {
      redirectToServerError()
    }
    // Вьюхи показывают `e.message`, а axios кладёт туда английское «Request failed with
    // status code 400». Подменяем на `detail` бэкенда либо на русский текст по статусу,
    // чтобы ни одно сообщение об ошибке не доходило до пользователя по-английски.
    error.message = httpErrorMessage(error.response?.status, error.response?.data)
    return Promise.reject(error)
  },
)

export default api
