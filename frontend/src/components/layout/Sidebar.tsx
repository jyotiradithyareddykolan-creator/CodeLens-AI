import React from 'react';
import { NavLink } from 'react-router-dom';
import {
  LayoutDashboard,
  FolderGit2,
  MessageSquareText,
  GitPullRequest,
  Network,
  History,
  Settings,
} from 'lucide-react';
import { BrandMark } from './BrandMark';

const primaryNav = [
  { name: 'Overview', href: '/', icon: LayoutDashboard, end: true },
  { name: 'Repositories', href: '/repositories', icon: FolderGit2 },
  { name: 'Codebase chat', href: '/chat', icon: MessageSquareText },
  { name: 'Pull requests', href: '/pull-requests', icon: GitPullRequest },
  { name: 'Dependencies', href: '/impact', icon: Network },
  { name: 'Review history', href: '/history', icon: History },
];

const NavItem: React.FC<{ name: string; href: string; icon: React.ElementType; end?: boolean }> = ({ name, href, icon: Icon, end }) => (
  <NavLink
    to={href}
    end={end}
    title={name}
    className={({ isActive }) =>
      `group relative flex h-8 items-center gap-2.5 rounded-md px-2.5 text-sm transition-colors ${
        isActive ? 'bg-surface font-medium text-ink shadow-press ring-1 ring-line' : 'text-ink-muted hover:bg-ink/[0.04] hover:text-ink'
      }`
    }
  >
    {({ isActive }) => (
      <>
        {isActive && <span aria-hidden className="absolute -left-3 top-1.5 bottom-1.5 w-0.5 rounded-r bg-accent" />}
        <Icon className={`h-4 w-4 shrink-0 ${isActive ? 'text-accent' : 'text-ink-faint group-hover:text-ink-muted'}`} strokeWidth={1.75} />
        <span className="hidden truncate md:inline">{name}</span>
      </>
    )}
  </NavLink>
);

export const Sidebar: React.FC = () => {
  return (
    <aside className="sticky top-0 flex h-screen w-14 shrink-0 flex-col border-r border-line bg-sidebar md:w-56">
      <div className="flex h-14 items-center gap-2.5 px-4 md:px-5">
        <BrandMark className="h-6 w-6 shrink-0 text-ink" />
        <span className="hidden font-display text-[15px] font-semibold tracking-[-0.01em] text-ink md:inline">CodeLens</span>
      </div>

      <nav aria-label="Main" className="flex-1 space-y-0.5 px-3 pt-2">
        {primaryNav.map((item) => (
          <NavItem key={item.href} {...item} />
        ))}
      </nav>

      <div className="border-t border-line px-3 py-3">
        <NavItem name="Settings" href="/settings" icon={Settings} />
      </div>
    </aside>
  );
};
