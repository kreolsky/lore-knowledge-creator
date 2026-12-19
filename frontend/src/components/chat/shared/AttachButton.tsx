import { useRef } from 'react';
import { Paperclip } from 'lucide-react';
import { Button } from '../../ui';
import { useTranslation } from '../../../i18n';

interface AttachButtonProps {
  /** Restricts the picker to images (the surface takes no other files). */
  imagesOnly: boolean;
  onFiles: (files: File[]) => void;
}

/** Paperclip → the system file picker; picked files go to the chat's shared router. */
export function AttachButton({ imagesOnly, onFiles }: AttachButtonProps) {
  const { t } = useTranslation();
  const inputRef = useRef<HTMLInputElement>(null);
  return (
    <>
      {/* WHY composer variant: the darker-than-field fill the persona Dropdown beside it rests on. */}
      <Button
        variant="composer"
        size="md-square"
        title={t('chatAttachTitle')}
        onClick={() => inputRef.current?.click()}
      >
        <Paperclip size={14} />
      </Button>
      {/* WHY a raw input: a hidden native file picker, not a text field FieldInput styles. */}
      {/* eslint-disable-next-line react/forbid-elements */}
      <input
        ref={inputRef}
        type="file"
        multiple
        hidden
        accept={imagesOnly ? 'image/*' : undefined}
        onChange={e => {
          const input = e.currentTarget;
          onFiles(Array.from(input.files ?? []));
          // WHY: reset so picking the same file again fires onChange.
          input.value = '';
        }}
      />
    </>
  );
}
