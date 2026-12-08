import { Component } from 'react';
import BriefMindWorkbench from './workbench/BriefMindWorkbench';

class WorkbenchErrorBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, errorMessage: '' };
  }

  static getDerivedStateFromError(error) {
    return {
      hasError: true,
      errorMessage: error?.message || 'An unexpected UI error occurred.',
    };
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="flex h-screen w-screen flex-col items-center justify-center bg-[#181818] p-6 text-[#e8eaed]">
          <div className="max-w-md rounded-lg border border-[#3c3c3c] bg-[#222326] p-5 text-center space-y-3">
            <div className="text-sm font-semibold">BriefMind recovered from a UI error</div>
            <p className="font-mono text-xs text-rose-300">{this.state.errorMessage}</p>
            <button
              type="button"
              onClick={() => {
                this.setState({ hasError: false, errorMessage: '' });
                window.location.reload();
              }}
              className="rounded bg-[#4f8ff7] px-3.5 py-1.5 text-xs font-medium text-white hover:opacity-90"
            >
              Reload Workbench
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}

export default function App() {
  return (
    <WorkbenchErrorBoundary>
      <BriefMindWorkbench />
    </WorkbenchErrorBoundary>
  );
}
