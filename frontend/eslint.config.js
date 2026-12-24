/**
 * ARCH: ESLint enforces UI component library usage.
 * Raw <button>, <input>, <textarea>, <select> are errors in new/unmigrated files.
 * This prevents agents from introducing unstyled interactive elements.
 *
 * Files with intentional raw HTML (inline rename, resizer handles, file inputs,
 * CSS state machines) are listed in the legacy-exceptions block below.
 * Migrate them to UI components gradually — then remove the exception.
 */
import js from '@eslint/js';
import tseslint from 'typescript-eslint';
import react from 'eslint-plugin-react';
import reactHooks from 'eslint-plugin-react-hooks';
// WHY: no a11y lint: the product targets desktop with a mouse and phones with touch;
// keyboard/screen-reader accessibility is a separate project, not a gradual lint (operator 2026-12-20).

// --- Agent safety: button colors come from ui/fills.ts only ---
// INVARIANT: a colored button look is a constant in src/components/ui/fills.ts; nothing else paints one.
// Why: a hand-mixed bg-accent/15 in IconButton and a `bg-accent!` override in references drifted
// from the Send button's accent more than once (2026-12-21) — the lint makes the bypass unwritable.
const NO_IMPORTANT_OVERRIDE = {
  selector: 'Literal[value=/(^|\\s)!?(bg|text|border)-\\S*!|(^|\\s)!(bg|text|border)-/]',
  message: 'No !important utility overrides — use a component prop (Button variant / IconButton pressed+color).',
};
const NO_BUTTON_CLASSNAME_FILL = {
  selector: 'JSXOpeningElement[name.name=/^(Button|IconButton)$/] JSXAttribute[name.name="className"] Literal[value=/(^|\\s)(hover:)?bg-/]',
  message: 'Button/IconButton background comes from its props (fills.ts), never from className.',
};
const NO_FILL_OUTSIDE_FILLS = {
  selector: 'Literal[value=/(^|\\s)(hover:)?bg-((accent|red|green|amber)(?![\\w-])|\\[var\\(--(red|green|accent|color-highlight))/]',
  message: 'A colored button fill lives in ./fills.ts — import the constant.',
};

export default tseslint.config(
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ['src/**/*.{ts,tsx}'],
    plugins: { react, 'react-hooks': reactHooks },
    settings: { react: { version: 'detect' } },
    rules: {
      // --- Hooks safety ---
      'react-hooks/rules-of-hooks': 'error',
      // WHY error: a deliberate omission carries a WHY and a disable line, so every report is a real one.
      'react-hooks/exhaustive-deps': 'error',
      // --- Agent safety: enforce UI component library ---
      'react/forbid-elements': ['error', {
        forbid: [
          { element: 'button', message: 'Use <Button> or <IconButton> from ./ui' },
          { element: 'input', message: 'Use <FieldInput> from ./ui' },
          { element: 'textarea', message: 'Use <FieldTextarea> from ./ui' },
          { element: 'select', message: 'Use <Dropdown> from ./ui (size="lg" next to a FieldInput)' },
        ],
      }],
      // --- Agent safety: no implicit any ---
      '@typescript-eslint/no-explicit-any': 'error',
      // Permit unused vars prefixed with _
      '@typescript-eslint/no-unused-vars': ['error', { argsIgnorePattern: '^_', varsIgnorePattern: '^_' }],
      // Allow empty catch blocks and ternary expressions used for side effects
      'no-empty': ['error', { allowEmptyCatch: true }],
      '@typescript-eslint/no-unused-expressions': 'off',
      'no-restricted-syntax': ['error', NO_IMPORTANT_OVERRIDE, NO_BUTTON_CLASSNAME_FILL],
    },
    linterOptions: {
      reportUnusedDisableDirectives: 'error',
    },
  },
  // UI primitives define the raw elements — exempt by design
  {
    files: ['src/components/ui/**'],
    rules: { 'react/forbid-elements': 'off' },
  },
  // FieldInput's onPanel/compact/invalid overrides are its own props (same allowlist as styling-gate).
  {
    files: ['src/components/ui/FieldInput.tsx'],
    rules: { 'no-restricted-syntax': ['error', NO_BUTTON_CLASSNAME_FILL] },
  },
  // The button primitives may not define a colored fill inline — only through fills.ts.
  {
    files: ['src/components/ui/Button.tsx', 'src/components/ui/IconButton.tsx'],
    rules: { 'no-restricted-syntax': ['error', NO_IMPORTANT_OVERRIDE, NO_BUTTON_CLASSNAME_FILL, NO_FILL_OUTSIDE_FILLS] },
  },
  // Editor integrations (CM6 widgets, selection toolbar, etc.) — exempt
  {
    files: ['src/components/editor/**'],
    rules: { 'react/forbid-elements': 'off' },
  },
  // Legacy exceptions: files with intentional raw HTML not yet migrated.
  // Each has inline rename inputs, hover-revealed action buttons, resizer handles,
  // file inputs, or CSS state-machine elements that don't fit UI components yet.
  // TODO: migrate these to UI components and remove from this list.
  {
    files: [
      'src/components/Breadcrumb.tsx',    // inline rename input + button (ch-unit sized)
      'src/components/Sidebar.tsx',       // inline rename input + doc-item action buttons
      'src/components/DocumentTree.tsx',  // doc-item action buttons + inline rename (extracted from Sidebar)
      'src/components/references/RefCard.tsx', // gear zone action buttons (same pattern as DocumentTree)
      'src/components/DocumentPickerPopup.tsx', // link-suggest-item buttons (same pattern as LinkSuggestionsPopup)
      'src/components/ReferencesPanel.tsx', // file input type="file" (hidden)
      'src/components/admin/SkillsSection.tsx', // file input type="file" (hidden, zip import)
      'src/components/ApiKeyManager.tsx',  // copy button + API key input
      'src/pages/ProjectPage.tsx',        // resizer drag handles
      'src/components/ProjectShell.tsx',  // tab-bar buttons + resizer handles (shared chrome extracted from ProjectPage)
      'src/components/SectionShell.tsx',  // tab-bar buttons + resizer (same chrome as ProjectShell, section surfaces)
      'src/pages/AdminPage.tsx',          // user management forms + action buttons
      'src/components/Header.tsx',        // recording button (CSS state machine: recording/idle/recognizing)
    ],
    rules: { 'react/forbid-elements': 'off' },
  },
  // Ignore test files, config, and the generated dsh conversation bundle
  // (built inside the harness image, see harness-driver/conversation/).
  {
    ignores: ['**/*.test.ts', '**/*.test.tsx', 'vite.config.ts', 'src/dsh/**'],
  },
);
