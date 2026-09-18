import { useMeshSocket } from "./hooks/useMeshSocket";
import { Widget } from "./components/Widget";
import { ConsoleView } from "./console/ConsoleView";

// Each Tauri window loads this same bundle; the `view` query parameter in
// its configured URL decides which surface it shows.
const VIEW = new URLSearchParams(window.location.search).get("view");

function App() {
  if (VIEW === "console") {
    return <ConsoleView />;
  }
  return <MeshWidget />;
}

function MeshWidget() {
  const { state, text, toggleListen } = useMeshSocket();

  return (
    <div className="flex h-screen w-screen items-start justify-center bg-transparent p-4">
      <Widget state={state} text={text} onToggleListen={toggleListen} />
    </div>
  );
}

export default App;
