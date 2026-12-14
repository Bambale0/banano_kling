'use client'

import { useState } from 'react'
import { Download } from 'lucide-react'
import { Button } from '@/components/ui/button'
import type { StudioVideoDownload } from '@/lib/types'

export function StudioVideoDownloadButton({ download }: { download: StudioVideoDownload }) {
  const [offerBrowser, setOfferBrowser] = useState(false)

  return (
    <div className="space-y-2">
      <Button asChild size="lg" className="w-full">
        <a
          href={download.browser_url}
          target="_blank"
          rel="noopener noreferrer"
          onClick={event => {
            const app = window.Telegram?.WebApp
            try {
              if (app?.platform === 'ios' && app.isVersionAtLeast?.('8.0')
                && app.downloadFile && download.native_url && download.file_name) {
                const expires = Number(new URL(download.native_url).searchParams.get('expires'))
                if (expires > Date.now() / 1000) {
                  app.downloadFile({ url: download.native_url, file_name: download.file_name }, accepted => {
                    setOfferBrowser(!accepted)
                  })
                  event.preventDefault()
                  return
                }
              }
              if (app?.platform && app.platform !== 'unknown' && app.openLink) {
                app.openLink(download.browser_url)
                event.preventDefault()
              }
            } catch {
              setOfferBrowser(true)
            }
          }}
        >
          <Download className="mr-2 h-4 w-4" aria-hidden="true" />
          Скачать видео
        </a>
      </Button>
      {offerBrowser && (
        <a href={download.browser_url} target="_blank" rel="noopener noreferrer"
          className="inline-flex min-h-11 items-center text-sm underline"
          onClick={event => {
            const app = window.Telegram?.WebApp
            try {
              if (app?.openLink) { app.openLink(download.browser_url); event.preventDefault() }
            } catch { /* Continue with the attachment link. */ }
          }}>
          Скачать через браузер
        </a>
      )}
    </div>
  )
}
