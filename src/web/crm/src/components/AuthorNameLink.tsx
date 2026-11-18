export const authorProfileHref = (authorId: string): string => `#/authors/${encodeURIComponent(authorId)}`;

export default function AuthorNameLink({ authorId, nick, className = '' }: {
  authorId: string;
  nick: string;
  className?: string;
}) {
  return (
    <a
      href={authorProfileHref(authorId)}
      draggable={false}
      onDragStart={event => event.preventDefault()}
      aria-label={`Открыть карточку автора ${nick}`}
      title="Открыть карточку автора"
      className={`min-w-0 truncate rounded-sm hover:text-brand-600 hover:underline underline-offset-2 outline-none focus-visible:ring-2 focus-visible:ring-brand-300 ${className}`}
    >
      {nick}
    </a>
  );
}
