import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, test } from 'vitest';
import { DataTable } from './DataTable';
import type { Column } from './DataTable';

interface Row {
  readonly id: string;
  readonly score: number;
}

const rows: Row[] = Array.from({ length: 7 }, (_, i) => ({ id: `r${i}`, score: i }));
const columns: Column<Row>[] = [
  { key: 'id', header: 'Id' },
  { key: 'score', header: 'Score', sortable: true },
];

function bodyRows(): number {
  return document.querySelectorAll('tbody tr').length;
}

describe('DataTable pageSize', () => {
  test('shows the first page and a button for the rest', () => {
    render(<DataTable columns={columns} data={rows} keyExtractor={(r) => r.id} pageSize={3} />);

    expect(bodyRows()).toBe(3);
    fireEvent.click(screen.getByRole('button', { name: /Show 3 more/ }));
    expect(bodyRows()).toBe(6);
    fireEvent.click(screen.getByRole('button', { name: /Show 1 more/ }));
    expect(bodyRows()).toBe(7);
    expect(screen.queryByRole('button', { name: /more/ })).not.toBeInTheDocument();
  });

  test('sorting orders every row, not just the visible page', () => {
    render(<DataTable columns={columns} data={rows} keyExtractor={(r) => r.id} pageSize={3} />);

    fireEvent.click(screen.getByText('Score'));
    fireEvent.click(screen.getByText('Score'));

    expect(document.querySelector('tbody tr td')?.textContent).toBe('r6');
  });

  test('without a page size every row shows', () => {
    render(<DataTable columns={columns} data={rows} keyExtractor={(r) => r.id} />);
    expect(bodyRows()).toBe(7);
  });
});
