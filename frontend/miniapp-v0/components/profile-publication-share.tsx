'use client'

import { Send, Share2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { currentAccountPlatform, platformMiniAppUrl } from '@/lib/account-platform'
import { isHiddenImageModel } from '@/lib/hidden-image-models'
import { telegramForwardLink, tryOpenTelegramShareLink } from '@/lib/share-link-navigation'
import type { FeedItem } from '@/lib/types'

export function ProfilePublicationShare({ item, botUsername, referralCode }: {
  item: FeedItem
  botUsername?: string
  referralCode: string
}) {
  if (
    currentAccountPlatform() !== 'telegram' || !item.is_mine || item.is_profile_visible === false ||
    (item.publication_scope !== 'profile' && item.publication_scope !== 'feed') ||
    (item.gen_type !== 'image' && item.gen_type !== 'video') ||
    isHiddenImageModel(item.model) || !Number.isSafeInteger(item.id) || item.id < 1
  ) return null

  const suffix = /^[A-Z0-9]+$/.test(referralCode) ? `_ref_${referralCode}` : ''
  const repeat = platformMiniAppUrl(`remix_${item.id}${suffix}`, botUsername)
  const share = telegramForwardLink(repeat)
  if (!share) return null
  const channelEntry = new URL(repeat)
  channelEntry.search = ''
  channelEntry.searchParams.set('start', `feed_${item.id}`)

  const actions = [
    { href: share, label: 'Отправить ссылку (без кнопки)', Icon: Send },
    ...(!item.feed_blurred ? [{ href: channelEntry.toString(), label: 'Поделиться постом с кнопкой', Icon: Share2 }] : []),
  ]
  return actions.map(({ href, label, Icon }) => (
    <Button asChild key={label} variant="secondary" className="min-h-11 rounded-full px-3">
      <a href={href} target="_blank" rel="noopener noreferrer" onClick={(event) => {
        if (tryOpenTelegramShareLink(href)) event.preventDefault()
      }}>
        <Icon className="h-4 w-4" aria-hidden="true" />
        <span>{label}</span>
      </a>
    </Button>
  ))
}
