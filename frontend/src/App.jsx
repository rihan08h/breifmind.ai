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
        <div className="flex h-screen w-screen flex-col items-center justify-center bg-[#131417] p-6 text-[#f2f4f8]">
          <div className="max-w-md rounded-xl border border-[#373c4a] bg-[#22252e] p-6 text-center space-y-3.5 shadow-2xl">
            <div className="text-[16px] font-semibold">BriefMind recovered from a UI error</div>
            <p className="font-mono text-[13px] text-rose-300">{this.state.errorMessage}</p>
            <button
              type="button"
              onClick={() => {
                this.setState({ hasError: false, errorMessage: '' });
                window.location.reload();
              }}
              className="rounded-lg bg-[#5b93ff] px-4 py-2 text-[13.5px] font-medium text-white hover:bg-[#73a4ff]"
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
