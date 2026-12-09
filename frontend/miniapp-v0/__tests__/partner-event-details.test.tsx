import '@testing-library/jest-dom'
import { render, screen } from '@testing-library/react'
import { PartnerEventDetails } from '@/components/partner-event-details'

test('shows actual ledger and invoice dates as different Moscow events', () => {
  render(<PartnerEventDetails detail="payments" entry={{
    id: 'buy', commission_recorded: true,
    invoice_at: '2026-12-08T09:00:00Z', created_at: '2026-12-08T10:00:00Z',
  }}/>)
  expect(screen.getByText('Покупка подтверждена')).toBeInTheDocument()
  expect(screen.getByText('Счёт выставлен:')).toHaveTextContent('12:00 МСК')
  expect(screen.getByText('Дата начисления комиссии:')).toHaveTextContent('13:00 МСК')
})

test('old purchases do not imply a known commission date', () => {
  render(<PartnerEventDetails detail="payments" entry={{
    id: 'old', commission_recorded: false,
    invoice_at: '2026-12-08T09:00:00Z', created_at: '2026-12-08T09:00:00Z',
  }}/>)
  expect(screen.getByText('Счёт выставлен:')).toHaveTextContent('12:00 МСК')
  expect(screen.queryByText('Дата начисления комиссии:')).not.toBeInTheDocument()
})

test('distinguishes known repeat credits from missing credits', () => {
  const { rerender } = render(<PartnerEventDetails detail="repeats" entry={{
    id: 'repeat', amount_rub: 5, credits_spent: 7.25, source_type: 'feed',
  }}/>)
  expect(screen.getByText('Расход за повтор: 7,25 🍌')).toBeInTheDocument()
  expect(screen.getByText('Источник повтора: Публикация из ленты')).toBeInTheDocument()
  rerender(<PartnerEventDetails detail="repeats" entry={{
    id: 'repeat', amount_rub: 5, credits_spent: 7.25, source_type: 'prompt',
  }}/>)
  expect(screen.getByText('Источник повтора: Опубликованный промпт')).toBeInTheDocument()
  rerender(<PartnerEventDetails detail="repeats" entry={{
    id: 'repeat', amount_rub: 5, credits_spent: null, source_type: 'unsupported',
  }}/>)
  expect(screen.getByText('Расход за повтор: нет данных')).toBeInTheDocument()
  expect(screen.getByText('Источник повтора: нет данных')).toBeInTheDocument()
})

test('does not present a payout status update as the payment date', () => {
  render(<PartnerEventDetails detail="withdrawals" entry={{
    id: 'payout', status: 'completed', created_at: '2026-12-08T09:00:00Z', updated_at: '2026-12-08T10:00:00Z',
  }}/>)
  expect(screen.getByText('Статус: Отмечено выплаченным')).toBeInTheDocument()
  expect(screen.getByText('Дата заявки:')).toHaveTextContent('12:00 МСК')
  expect(screen.getByText('Обновление записи:')).toHaveTextContent('13:00 МСК')
  expect(screen.getByText('Фактическая дата выплаты: нет данных')).toBeInTheDocument()
})
