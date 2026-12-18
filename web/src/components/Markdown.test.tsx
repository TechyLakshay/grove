import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { Markdown } from './Markdown';

describe('Markdown', () => {
  it('never turns raw HTML in a message into elements', () => {
    const text =
      'Hello <script>alert(1)</script> <img src="https://tracker.example/p.gif"> <b>bold</b>';
    const { container } = render(<Markdown text={text} />);
    expect(container.querySelector('script')).toBeNull();
    expect(container.querySelector('img')).toBeNull();
    expect(container.querySelector('b')).toBeNull();
  });

  it('shows Markdown images as their alt text instead of loading them', () => {
    const { container } = render(<Markdown text="![a chart](https://tracker.example/open.png)" />);
    expect(container.querySelector('img')).toBeNull();
    expect(container.textContent).toContain('[image: a chart]');
  });

  it('opens links in a new tab without opener or referrer', () => {
    const { getByRole } = render(<Markdown text="See [the docs](https://example.com/docs)." />);
    const link = getByRole('link', { name: 'the docs' });
    expect(link).toHaveAttribute('href', 'https://example.com/docs');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  });

  it('drops javascript: links', () => {
    const { container } = render(<Markdown text="[click](javascript:alert(1))" />);
    for (const link of container.querySelectorAll('a')) {
      expect(link.getAttribute('href') ?? '').not.toContain('javascript:');
    }
  });

  it('renders GitHub-style tables', () => {
    const { container } = render(<Markdown text={'| a | b |\n|---|---|\n| 1 | 2 |'} />);
    expect(container.querySelector('table')).not.toBeNull();
  });
});
