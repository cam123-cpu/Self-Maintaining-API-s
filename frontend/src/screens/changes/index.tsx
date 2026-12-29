import { useParams } from "react-router";
import { ReleaseList } from "./ReleaseList.tsx";
import { ReleaseScreen } from "./ReleaseScreen.tsx";

export default function Changes() {
  const { releaseId } = useParams();
  return releaseId === undefined ? <ReleaseList /> : <ReleaseScreen releaseId={releaseId} />;
}
