import ReactMarkdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';

// Message text is untrusted (it can quote emails and web pages). react-markdown never renders
// raw HTML on its own, and we add no plugin that would. Images are replaced by their alt text
// so a message can't load a tracking pixel, and links open in a new tab without a referrer.
const components: Components = {
  a: ({ href, children }) => (
    <a href={href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  ),
  img: ({ alt }) => <span className="markdown-image">[image{alt ? `: ${alt}` : ''}]</span>,
};

/** Shows Markdown from the model safely: no raw HTML, no images. */
export function Markdown({ text }: { text: string }) {
  return (
    <div className="markdown">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components} skipHtml>
        {text}
      </ReactMarkdown>
    </div>
  );
}
