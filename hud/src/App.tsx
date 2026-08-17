import { useMeshSocket } from "./hooks/useMeshSocket";
import { Widget } from "./components/Widget";

function App() {
  const { state, text, toggleListen } = useMeshSocket();

  return (
    <div className="flex h-screen w-screen items-start justify-end bg-transparent p-4">
      <Widget state={state} text={text} onToggleListen={toggleListen} />
    </div>
  );
}

export default App;
