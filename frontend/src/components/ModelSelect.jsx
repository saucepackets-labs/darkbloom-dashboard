import { Select } from "@base-ui/react/select";

// Model picker on the Control tab (base-ui Select). items: [{ value, label }].
export function ModelSelect({ items, value, onChange, disabled }) {
  return (
    <Select.Root items={items} value={value} onValueChange={(v) => v && onChange(v)} disabled={disabled}>
      <Select.Trigger className="b sel" aria-label="Model to switch to">
        <Select.Value placeholder="Pick a model" />
        <Select.Icon><svg width="14" height="14" viewBox="0 0 16 16" fill="currentColor"><path d="M11 10H5l3 3.5zm0-4H5l3-3.5z" /></svg></Select.Icon>
      </Select.Trigger>
      <Select.Portal>
        <Select.Positioner className="sel-pos" sideOffset={6} alignItemWithTrigger={false}>
          <Select.Popup className="sel-pop">
            <Select.List>
              {items.map((it) => (
                <Select.Item key={it.value} value={it.value} className="sel-item">
                  <Select.ItemIndicator><svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8"><path d="m2.5 8.5 4 4 7-9" /></svg></Select.ItemIndicator>
                  <Select.ItemText style={{ gridColumn: 2 }}>{it.label}</Select.ItemText>
                </Select.Item>
              ))}
            </Select.List>
          </Select.Popup>
        </Select.Positioner>
      </Select.Portal>
    </Select.Root>
  );
}
