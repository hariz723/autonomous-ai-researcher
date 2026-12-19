import { useRef, useState } from 'react';
import { UploadCloud } from 'lucide-react';
import { documentsApi } from '../api/endpoints';
import { useToast } from '../contexts/ToastContext';
import type { DocumentResponse, DocumentVisibility } from '../types/api';

const ACCEPTED_EXTENSIONS = ['.pdf', '.txt', '.md', '.markdown', '.docx'];

export function FileDropzone({
  visibility = 'workspace',
  maxUploadMb = 50,
  onUploaded,
  documentFamilyId,
}: {
  visibility?: DocumentVisibility;
  maxUploadMb?: number;
  onUploaded?: (doc: DocumentResponse) => void;
  documentFamilyId?: string;
}) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const { pushToast } = useToast();
  const [dragging, setDragging] = useState(false);
  const [uploadingCount, setUploadingCount] = useState(0);

  const validateFile = (file: File): string | null => {
    const lower = file.name.toLowerCase();
    const validExt = ACCEPTED_EXTENSIONS.some((ext) => lower.endsWith(ext));
    if (!validExt) {
      return `Unsupported format for "${file.name}". Allowed: PDF, TXT, MD, DOCX.`;
    }
    if (file.size === 0) {
      return `File "${file.name}" is empty.`;
    }
    if (file.size > maxUploadMb * 1024 * 1024) {
      return `File "${file.name}" exceeds the ${maxUploadMb} MB limit.`;
    }
    return null;
  };

  const handleFiles = async (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return;
    const files = Array.from(fileList);

    for (const file of files) {
      const err = validateFile(file);
      if (err) {
        pushToast({ title: 'Upload rejected', message: err, variant: 'error' });
        continue;
      }

      setUploadingCount((c) => c + 1);
      try {
        const res = await documentsApi.upload({
          file,
          visibility,
          documentFamilyId,
        });
        if (res.deduplicated) {
          pushToast({
            title: 'Existing document reused',
            message: `${res.filename} matched an active file (SHA-256 deduplication).`,
            variant: 'info',
          });
        } else {
          pushToast({
            title: 'Document queued for indexing',
            message: `${res.filename} (v${res.version_number})`,
            variant: 'success',
          });
        }
        onUploaded?.(res);
      } catch (uploadErr) {
        const msg = uploadErr instanceof Error ? uploadErr.message : 'Upload failed.';
        pushToast({ title: `Failed to upload ${file.name}`, message: msg, variant: 'error' });
      } finally {
        setUploadingCount((c) => Math.max(0, c - 1));
      }
    }
  };

  return (
    <div
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        void handleFiles(e.dataTransfer.files);
      }}
      className={`flex flex-col items-center justify-center rounded-lg border-2 border-dashed px-4 py-6 text-center transition-colors ${
        dragging
          ? 'border-[#1D4ED8] bg-[#EFF6FF]'
          : 'border-[#E4E7EC] bg-white hover:border-[#98A2B3]'
      }`}
    >
      <UploadCloud className="h-7 w-7 text-[#475467]" />
      <p className="mt-2 text-sm font-medium text-[#101828]">
        {uploadingCount > 0
          ? `Uploading ${uploadingCount} file${uploadingCount > 1 ? 's' : ''}...`
          : 'Drop PDF, TXT, MD, or DOCX files here'}
      </p>
      <p className="mt-0.5 text-xs text-[#475467]">Maximum {maxUploadMb} MB per file</p>
      <input
        ref={inputRef}
        type="file"
        multiple
        accept=".pdf,.txt,.md,.markdown,.docx"
        className="hidden"
        onChange={(e) => {
          void handleFiles(e.target.files);
          e.target.value = '';
        }}
      />
      <button
        type="button"
        disabled={uploadingCount > 0}
        onClick={() => inputRef.current?.click()}
        className="mt-3 rounded-md border border-[#E4E7EC] bg-[#F7F8FA] px-3 py-1.5 text-xs font-medium text-[#101828] hover:bg-[#F0F2F6] disabled:opacity-50"
      >
        Choose files
      </button>
    </div>
  );
}
