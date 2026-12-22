import {AnalysisHistory} from '../features/history/AnalysisHistory'
import {PageHeading, Button} from '../components/ui'
import {Icon} from '../components/Icon'
import {useProjectSpace} from './WorkspacePage'

export function AnalysisHistoryPage() {
  const {project, ask} = useProjectSpace()
  return <>
    <PageHeading title="分析历史" subtitle={project.name + ' · 查看此前的问题和回答。'}>
      <Button disabled={!ask} onClick={() => ask?.()}><Icon name="plus" />新建分析</Button>
    </PageHeading>
    <AnalysisHistory projectId={project.id} ask={ask} />
  </>
}
