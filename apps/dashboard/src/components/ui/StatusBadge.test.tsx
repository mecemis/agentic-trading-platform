import { render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import i18n from '@/i18n';
import { StatusBadge } from './StatusBadge';

afterEach(async () => {
  await i18n.changeLanguage('en');
});

describe('StatusBadge text', () => {
  it('translates a known status when no label is given', async () => {
    await i18n.changeLanguage('tr');
    render(<StatusBadge status="healthy" />);
    expect(screen.getByText('sağlıklı')).toBeInTheDocument();
  });

  it('matches the status case-insensitively', async () => {
    await i18n.changeLanguage('tr');
    render(<StatusBadge status="FILLED" />);
    expect(screen.getByText('gerçekleşti')).toBeInTheDocument();
  });

  it('shows an unknown status as it came', async () => {
    await i18n.changeLanguage('tr');
    render(<StatusBadge status="half_open" />);
    expect(screen.getByText('half_open')).toBeInTheDocument();
  });

  it('keeps an explicit label untouched', async () => {
    await i18n.changeLanguage('tr');
    render(<StatusBadge status="healthy" label="custom" />);
    expect(screen.getByText('custom')).toBeInTheDocument();
  });

  it('reads a machine word given as the term in the UI language', async () => {
    await i18n.changeLanguage('tr');
    render(<StatusBadge status="success" term="low" />);
    expect(screen.getByText('düşük')).toBeInTheDocument();
  });

  it('shows an unknown term as it came', async () => {
    await i18n.changeLanguage('tr');
    render(<StatusBadge status="success" term="half_open" />);
    expect(screen.getByText('half_open')).toBeInTheDocument();
  });

  it('reads the status in English under the English locale', () => {
    render(<StatusBadge status="degraded" />);
    expect(screen.getByText('degraded')).toBeInTheDocument();
  });
});
