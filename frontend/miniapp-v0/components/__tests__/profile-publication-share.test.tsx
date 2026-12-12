import '@testing-library/jest-dom'
import { fireEvent, render, screen } from '@testing-library/react'
import { ProfilePublicationShare } from '@/components/profile-publication-share'
import type { FeedItem } from '@/lib/types'

const item = { id: 456, gen_type: 'image', model: 'banana_2', is_mine: true,
  is_profile_visible: true, publication_scope: 'profile' } as FeedItem

it.each(['image', 'video'] as const)('shares an existing %s from the profile without forwarding media', (gen_type) => {
  const openTelegramLink = jest.fn()
  window.Telegram!.WebApp!.openTelegramLink = openTelegramLink
  render(<ProfilePublicationShare item={{ ...item, gen_type }} botUsername="FixtureBot" referralCode="OWNER" />)
  const share = screen.getByRole('link', { name: 'Отправить ссылку (без кнопки)' })
  const shareHref = new URL(share.getAttribute('href')!)
  expect(shareHref.pathname).toBe('/share/url')
  expect([...shareHref.searchParams]).toEqual([['url', 'https://t.me/FixtureBot?startapp=remix_456_ref_OWNER']])
  fireEvent.click(share)
  expect(openTelegramLink).toHaveBeenCalledWith(shareHref.toString())
  expect(screen.getByRole('link', { name: 'Поделиться постом с кнопкой' }))
    .toHaveAttribute('href', 'https://t.me/FixtureBot?start=feed_456')
})

it.each([{ is_mine: false }, { publication_scope: 'private' as const }, { is_profile_visible: false }])(
  'hides share actions for unavailable or non-owner work: %j', (state) => {
    render(<ProfilePublicationShare item={{ ...item, ...state }} botUsername="FixtureBot" referralCode="OWNER" />)
    expect(screen.queryAllByRole('link')).toHaveLength(0)
  },
)

it('does not offer to post the file for a blurred profile publication', () => {
  render(<ProfilePublicationShare item={{ ...item, feed_blurred: true }} botUsername="FixtureBot" referralCode="OWNER" />)
  expect(screen.getByRole('link', { name: 'Отправить ссылку (без кнопки)' })).toBeVisible()
  expect(screen.queryByRole('link', { name: 'Поделиться постом с кнопкой' })).not.toBeInTheDocument()
})
