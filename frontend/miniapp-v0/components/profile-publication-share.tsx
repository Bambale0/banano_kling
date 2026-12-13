'use client'

import { Share2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { currentAccountPlatform, platformMiniAppUrl } from '@/lib/account-platform'
import { isHiddenImageModel } from '@/lib/hidden-image-models'
import { tryOpenTelegramShareLink } from '@/lib/share-link-navigation'
import type { FeedItem } from '@/lib/types'

export function ProfilePublicationShare({ item, botUsername }: {
  item: FeedItem
  botUsername?: string
}) {
  if (
    currentAccountPlatform() !== 'telegram' || !item.is_mine || item.is_profile_visible === false ||
    (item.publication_scope !== 'profile' && item.publication_scope !== 'feed') ||
    (item.gen_type !== 'image' && item.gen_type !== 'video') ||
    item.feed_blurred || item.media_unavailable || isHiddenImageModel(item.model) || !Number.isSafeInteger(item.id) || item.id < 1
  ) return null

  const miniApp = platformMiniAppUrl(`sharepost_${item.id}`, botUsername)
  if (!miniApp) return null
  const channelEntry = new URL(miniApp)
  channelEntry.search = ''
  channelEntry.searchParams.set('start', `sharepost_${item.id}`)
  const href = channelEntry.toString()

  return (
    <Button asChild variant="secondary" className="min-h-11 rounded-full px-3">
      <a href={href} target="_blank" rel="noopener noreferrer" onClick={(event) => {
        if (tryOpenTelegramShareLink(href)) event.preventDefault()
      }}>
        <Share2 className="h-4 w-4" aria-hidden="true" />
        <span>Поделиться</span>
      </a>
    </Button>
  )
}
