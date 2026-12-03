"""
Cable lookup and tracing for a whole concept at once.

Real components store their cable and traced path on the model; concept components
don't. Loading every cable and port mapping of the concept up front keeps the component
tables at a fixed number of queries, however many ports a device has.
"""
from .choices import ConceptComponentTypeChoices
from .models import ConceptCable, ConceptPortMapping

__all__ = ('ConceptPaths',)


class ConceptPaths:

    def __init__(self, concept_id):
        self._cables = {}
        cables = ConceptCable.objects.filter(termination_a__device__concept_id=concept_id).select_related(
            'termination_a__device__device_type', 'termination_b__device__device_type'
        )
        for cable in cables:
            self._cables[cable.termination_a_id] = cable
            self._cables[cable.termination_b_id] = cable

        # component pk -> [(own position, component on the other side, its position)]
        self._mappings = {}
        mappings = ConceptPortMapping.objects.filter(
            front_component__device__concept_id=concept_id
        ).select_related(
            'front_component__device__device_type', 'rear_component__device__device_type'
        ).order_by('front_position', 'rear_position')
        for mapping in mappings:
            front, rear = mapping.front_component, mapping.rear_component
            self._mappings.setdefault(front.pk, []).append((mapping.front_position, rear, mapping.rear_position))
            self._mappings.setdefault(rear.pk, []).append((mapping.rear_position, front, mapping.front_position))

    def get_cable(self, component):
        return self._cables.get(component.pk)

    def get_peer(self, component):
        """The component on the other end of this component's own cable."""
        cable = self.get_cable(component)
        if cable is None:
            return None
        return cable.termination_b if cable.termination_a_id == component.pk else cable.termination_a

    def get_mappings(self, component):
        return self._mappings.get(component.pk, [])

    def trace(self, component):
        """
        Follow the cable through any patch panels. Returns (segments, destination):
        segments are (near component, cable, far component) tuples, and destination is
        None when the path ends at a pass-through port, as in NetBox.
        """
        segments = []
        seen = set()
        # Which position of a multi-position rear port the signal entered, so that it
        # leaves the panel at the far end of the trunk by the matching front port.
        positions = []
        near = component

        while (cable := self.get_cable(near)) is not None and cable.pk not in seen:
            seen.add(cable.pk)
            far = self.get_peer(near)
            segments.append((near, cable, far))
            if not far.is_pass_through:
                return segments, far

            mappings = self.get_mappings(far)
            if far.component_type == ConceptComponentTypeChoices.TYPE_REAR_PORT and far.positions > 1 and positions:
                position = positions.pop()
                mappings = [mapping for mapping in mappings if mapping[0] == position]
            if len(mappings) != 1:
                # Not mapped, or split across several ports.
                break
            _, near, position = mappings[0]
            if near.component_type == ConceptComponentTypeChoices.TYPE_REAR_PORT and near.positions > 1:
                positions.append(position)

        return segments, None
