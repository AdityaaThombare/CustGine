import React from 'react'
import { PackageSearch } from 'lucide-react'

export default function EmptyState({ title = 'No data', description, icon: Icon = PackageSearch }) {
  return (
    <div
      role="region"
      aria-label={title}
      className="flex flex-col items-center justify-center gap-2 p-5 text-muted text-center"
    >
      <Icon size={36} aria-hidden="true" style={{ opacity: 0.45 }} />
      <div className="font-semibold text-secondary text-sm">{title}</div>
      {description && <div className="text-xs max-w-sm">{description}</div>}
    </div>
  )
}
