import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { AppProvider, useApp } from '../app-context'

function SessionState() {
  const { state } = useApp()
  return <output>{[state.mode, state.error].join(' ')}</output>
}

test('expired Telegram bootstrap stops background requests and a fresh launch opens', async () => {
  const message = 'Сессия Telegram истекла. Откройте Mini App заново из Telegram.'
  const originalFetch = global.fetch
  const fetchMock = jest.fn(async (_url, init) => {
    const fresh = JSON.parse(String(init.body)).init_data === 'fresh'
    return {
      ok: fresh, status: fresh ? 200 : 401, headers: new Headers({'Content-Type': 'application/json'}),
      text: async () => JSON.stringify(fresh
        ? {ok: true, telegram_id: 1, image_models: [], video_models: [], recent_tasks: [], saved_references: []}
        : {ok: false, code: 'telegram_session_expired', error: message}),
    }
  })
  global.fetch = fetchMock as unknown as typeof fetch
  const mount = () => render(<AppProvider><SessionState /></AppProvider>)
  try {
    window.history.replaceState({}, '', '/mini-app/#tgWebAppData=expired')
    const first = mount()
    await screen.findByText('locked ' + message)
    const calls = fetchMock.mock.calls.length
    jest.useFakeTimers()
    await act(async () => { fireEvent.focus(window); jest.advanceTimersByTime(65_000) })
    expect(fetchMock).toHaveBeenCalledTimes(calls)
    first.unmount()
    jest.useRealTimers()
    window.history.replaceState({}, '', '/mini-app/#tgWebAppData=fresh')
    mount()
    await waitFor(() => expect(screen.getByText('live')).toBeTruthy())
  } finally {
    jest.useRealTimers()
    delete window.__BANANO_TG_INIT_DATA__
    global.fetch = originalFetch
  }
})
