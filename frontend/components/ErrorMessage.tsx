import { ApiError } from '../lib/api';

type Props = {
  error: Error;
  onRetry: () => void;
};

export function ErrorMessage({ error, onRetry }: Props) {
  const message =
    error instanceof ApiError
      ? `Error ${error.status}: ${error.message.replace(/^HTTP \d+: /, '')}`
      : 'Unable to reach the server. Check your connection.';

  return (
    <div className="flex flex-col items-start gap-2 rounded-md border border-red-700 bg-gray-900 p-4 text-sm text-gray-100">
      <p>{message}</p>
      <button
        onClick={onRetry}
        className="rounded bg-red-700 px-3 py-1 text-xs font-semibold text-white hover:bg-red-800 focus:outline-none focus:ring-2 focus:ring-red-500"
      >
        Retry
      </button>
    </div>
  );
}
