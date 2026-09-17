import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import "katex/dist/katex.min.css";

/*
 * Assistant replies: Markdown with GFM tables/lists and LaTeX math
 *  ($...$ inline, $$...$$ display), rendered with KaTeX. 
*/
export function MarkdownMessage({ text }: { text: string }) {
  return (
    <div className="console-markdown">
      <ReactMarkdown remarkPlugins={[remarkGfm, remarkMath]} rehypePlugins={[rehypeKatex]}>
        {text}
      </ReactMarkdown>
    </div>
  );
}
