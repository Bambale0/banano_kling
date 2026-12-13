import '@testing-library/jest-dom'
import { fireEvent, render, screen } from '@testing-library/react'
import { ProfilePublicationShare } from '@/components/profile-publication-share'
import type { FeedItem } from '@/lib/types'

const item = { id: 456, gen_type: 'image', model: 'banana_2', is_mine: true,
  is_profile_visible: true, publication_scope: 'profile' } as FeedItem

it.each(['image', 'video'] as const)('shares an existing %s via one entry into the Telegram post composer', (gen_type) => {
  const openTelegramLink = jest.fn()
  window.Telegram!.WebApp!.openTelegramLink = openTelegramLink
  render(<ProfilePublicationShare item={{ ...item, gen_type }} botUsername="FixtureBot" />)
  const share = screen.getByRole('link', { name: 'Поделиться' })
  const href = 'https://t.me/FixtureBot?start=sharepost_456'
  expect(share).toHaveAttribute('href', href)
  fireEvent.click(share)
  expect(openTelegramLink).toHaveBeenCalledWith(href)
  expect(screen.getAllByRole('link')).toHaveLength(1)
})

it.each([{ is_mine: false }, { publication_scope: 'private' as const }, { is_profile_visible: false }])(
  'hides share actions for unavailable or non-owner work: %j', (state) => {
    render(<ProfilePublicationShare item={{ ...item, ...state }} botUsername="FixtureBot" />)
    expect(screen.queryAllByRole('link')).toHaveLength(0)
  },
)

it('does not offer to post the file for a blurred profile publication', () => {
  render(<ProfilePublicationShare item={{ ...item, feed_blurred: true }} botUsername="FixtureBot" />)
  expect(screen.queryByRole('link', { name: 'Поделиться' })).not.toBeInTheDocument()
})
