// Package exchangepb implements wire-compatible proto3 messages and gRPC
// client/server bindings matching proto/exchange.proto using official
// google.golang.org/protobuf descriptors and dynamicpb reflection so standard
// application/grpc+proto clients (Go, Python grpcio, grpcurl) interoperate
// byte-for-byte with zero external protoc build step.
package exchangepb

import (
	"context"
	"fmt"

	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/reflect/protodesc"
	"google.golang.org/protobuf/reflect/protoreflect"
	"google.golang.org/protobuf/types/descriptorpb"
	"google.golang.org/protobuf/types/dynamicpb"
)

const ServiceName = "datum.exchange.v1.ExchangeService"

var (
	fileDesc protoreflect.FileDescriptor
	msgDescs = map[string]protoreflect.MessageDescriptor{}
)

func strPtr(s string) *string                                      { return &s }
func int32Ptr(v int32) *int32                                      { return &v }
func labelOpt() *descriptorpb.FieldDescriptorProto_Label           { l := descriptorpb.FieldDescriptorProto_LABEL_OPTIONAL; return &l }
func labelRep() *descriptorpb.FieldDescriptorProto_Label           { l := descriptorpb.FieldDescriptorProto_LABEL_REPEATED; return &l }
func fieldType(t descriptorpb.FieldDescriptorProto_Type) *descriptorpb.FieldDescriptorProto_Type {
	return &t
}

func fScalar(name string, num int32, typ descriptorpb.FieldDescriptorProto_Type) *descriptorpb.FieldDescriptorProto {
	return &descriptorpb.FieldDescriptorProto{
		Name:   strPtr(name),
		Number: int32Ptr(num),
		Label:  labelOpt(),
		Type:   fieldType(typ),
	}
}

func fRepeatedScalar(name string, num int32, typ descriptorpb.FieldDescriptorProto_Type) *descriptorpb.FieldDescriptorProto {
	return &descriptorpb.FieldDescriptorProto{
		Name:   strPtr(name),
		Number: int32Ptr(num),
		Label:  labelRep(),
		Type:   fieldType(typ),
	}
}

func fRepeatedMsg(name string, num int32, typeName string) *descriptorpb.FieldDescriptorProto {
	return &descriptorpb.FieldDescriptorProto{
		Name:     strPtr(name),
		Number:   int32Ptr(num),
		Label:    labelRep(),
		Type:     fieldType(descriptorpb.FieldDescriptorProto_TYPE_MESSAGE),
		TypeName: strPtr(typeName),
	}
}

func init() {
	fdp := &descriptorpb.FileDescriptorProto{
		Name:    strPtr("exchange.proto"),
		Package: strPtr("datum.exchange.v1"),
		Syntax:  strPtr("proto3"),
		MessageType: []*descriptorpb.DescriptorProto{
			{Name: strPtr("HealthRequest")},
			{
				Name: strPtr("HealthResponse"),
				Field: []*descriptorpb.FieldDescriptorProto{
					fScalar("status", 1, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("database_ok", 2, descriptorpb.FieldDescriptorProto_TYPE_BOOL),
					fScalar("active_subscribers", 3, descriptorpb.FieldDescriptorProto_TYPE_INT64),
				},
			},
			{
				Name: strPtr("ListAssembliesRequest"),
				Field: []*descriptorpb.FieldDescriptorProto{
					fScalar("limit", 1, descriptorpb.FieldDescriptorProto_TYPE_INT32),
					fScalar("status_filter", 2, descriptorpb.FieldDescriptorProto_TYPE_STRING),
				},
			},
			{
				Name: strPtr("AssemblySummary"),
				Field: []*descriptorpb.FieldDescriptorProto{
					fScalar("id", 1, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("slug", 2, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("name", 3, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("family", 4, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("backend", 5, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("current_version", 6, descriptorpb.FieldDescriptorProto_TYPE_INT32),
					fScalar("current_revision_id", 7, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("status", 8, descriptorpb.FieldDescriptorProto_TYPE_STRING),
				},
			},
			{
				Name: strPtr("ListAssembliesResponse"),
				Field: []*descriptorpb.FieldDescriptorProto{
					fRepeatedMsg("assemblies", 1, ".datum.exchange.v1.AssemblySummary"),
				},
			},
			{
				Name: strPtr("ImpactRequest"),
				Field: []*descriptorpb.FieldDescriptorProto{
					fScalar("assembly_id", 1, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("component_key", 2, descriptorpb.FieldDescriptorProto_TYPE_STRING),
				},
			},
			{
				Name: strPtr("ImpactNode"),
				Field: []*descriptorpb.FieldDescriptorProto{
					fScalar("component_id", 1, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("component_key", 2, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("component_name", 3, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("owner_group", 4, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("material", 5, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("depth", 6, descriptorpb.FieldDescriptorProto_TYPE_INT32),
					fScalar("constraint_kind", 7, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("min_clearance_mm", 8, descriptorpb.FieldDescriptorProto_TYPE_DOUBLE),
					fScalar("tolerance_mm", 9, descriptorpb.FieldDescriptorProto_TYPE_DOUBLE),
					fRepeatedScalar("impact_path", 10, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("via_params_json", 11, descriptorpb.FieldDescriptorProto_TYPE_STRING),
				},
			},
			{
				Name: strPtr("ImpactResponse"),
				Field: []*descriptorpb.FieldDescriptorProto{
					fScalar("assembly_id", 1, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("origin_component_key", 2, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fRepeatedMsg("impacted", 3, ".datum.exchange.v1.ImpactNode"),
				},
			},
			{
				Name: strPtr("CommitRevisionRequest"),
				Field: []*descriptorpb.FieldDescriptorProto{
					fScalar("revision_id", 1, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("expected_version", 2, descriptorpb.FieldDescriptorProto_TYPE_INT32),
					fScalar("reviewer", 3, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("comment", 4, descriptorpb.FieldDescriptorProto_TYPE_STRING),
				},
			},
			{
				Name: strPtr("CommitRevisionResponse"),
				Field: []*descriptorpb.FieldDescriptorProto{
					fScalar("revision_id", 1, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("assembly_id", 2, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("new_version", 3, descriptorpb.FieldDescriptorProto_TYPE_INT32),
					fScalar("decision_id", 4, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("audit_event_id", 5, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("outbox_id", 6, descriptorpb.FieldDescriptorProto_TYPE_INT64),
					fScalar("committed_at", 7, descriptorpb.FieldDescriptorProto_TYPE_STRING),
				},
			},
			{
				Name: strPtr("RestoreRevisionRequest"),
				Field: []*descriptorpb.FieldDescriptorProto{
					fScalar("assembly_id", 1, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("target_revision_id", 2, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("reviewer", 3, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("comment", 4, descriptorpb.FieldDescriptorProto_TYPE_STRING),
				},
			},
			{
				Name: strPtr("RestoreRevisionResponse"),
				Field: []*descriptorpb.FieldDescriptorProto{
					fScalar("assembly_id", 1, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("restored_revision_id", 2, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("previous_revision_id", 3, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("new_version", 4, descriptorpb.FieldDescriptorProto_TYPE_INT32),
					fScalar("audit_event_id", 5, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("outbox_id", 6, descriptorpb.FieldDescriptorProto_TYPE_INT64),
				},
			},
			{
				Name: strPtr("ExecuteChangeRequestMsg"),
				Field: []*descriptorpb.FieldDescriptorProto{
					fScalar("change_request_id", 1, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("mode", 2, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("agent_count", 3, descriptorpb.FieldDescriptorProto_TYPE_INT32),
					fScalar("backend", 4, descriptorpb.FieldDescriptorProto_TYPE_STRING),
				},
			},
			{
				Name: strPtr("ExecuteChangeResponse"),
				Field: []*descriptorpb.FieldDescriptorProto{
					fScalar("execution_run_id", 1, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("change_request_id", 2, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("revision_id", 3, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("status", 4, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("validation_passed", 5, descriptorpb.FieldDescriptorProto_TYPE_BOOL),
				},
			},
			{
				Name: strPtr("StreamEventsRequest"),
				Field: []*descriptorpb.FieldDescriptorProto{
					fScalar("last_event_id", 1, descriptorpb.FieldDescriptorProto_TYPE_INT64),
					fScalar("assembly_id", 2, descriptorpb.FieldDescriptorProto_TYPE_STRING),
				},
			},
			{
				Name: strPtr("ExchangeEventMsg"),
				Field: []*descriptorpb.FieldDescriptorProto{
					fScalar("id", 1, descriptorpb.FieldDescriptorProto_TYPE_INT64),
					fScalar("event_type", 2, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("aggregate_id", 3, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("payload_json", 4, descriptorpb.FieldDescriptorProto_TYPE_STRING),
					fScalar("created_at", 5, descriptorpb.FieldDescriptorProto_TYPE_STRING),
				},
			},
		},
	}

	var err error
	fileDesc, err = protodesc.NewFile(fdp, nil)
	if err != nil {
		panic(fmt.Sprintf("failed to build exchange.proto descriptor: %v", err))
	}
	msgs := fileDesc.Messages()
	for i := 0; i < msgs.Len(); i++ {
		m := msgs.Get(i)
		msgDescs[string(m.Name())] = m
	}
}

func newDynamic(name string) *dynamicpb.Message {
	d, ok := msgDescs[name]
	if !ok {
		panic("unknown message descriptor: " + name)
	}
	return dynamicpb.NewMessage(d)
}

func setStr(m *dynamicpb.Message, field string, v string) {
	if v != "" {
		m.Set(m.Descriptor().Fields().ByName(protoreflect.Name(field)), protoreflect.ValueOfString(v))
	}
}
func getStr(m *dynamicpb.Message, field string) string {
	return m.Get(m.Descriptor().Fields().ByName(protoreflect.Name(field))).String()
}
func setI32(m *dynamicpb.Message, field string, v int32) {
	if v != 0 {
		m.Set(m.Descriptor().Fields().ByName(protoreflect.Name(field)), protoreflect.ValueOfInt32(v))
	}
}
func getI32(m *dynamicpb.Message, field string) int32 {
	return int32(m.Get(m.Descriptor().Fields().ByName(protoreflect.Name(field))).Int())
}
func setI64(m *dynamicpb.Message, field string, v int64) {
	if v != 0 {
		m.Set(m.Descriptor().Fields().ByName(protoreflect.Name(field)), protoreflect.ValueOfInt64(v))
	}
}
func getI64(m *dynamicpb.Message, field string) int64 {
	return m.Get(m.Descriptor().Fields().ByName(protoreflect.Name(field))).Int()
}
func setF64(m *dynamicpb.Message, field string, v float64) {
	if v != 0 {
		m.Set(m.Descriptor().Fields().ByName(protoreflect.Name(field)), protoreflect.ValueOfFloat64(v))
	}
}
func getF64(m *dynamicpb.Message, field string) float64 {
	return m.Get(m.Descriptor().Fields().ByName(protoreflect.Name(field))).Float()
}
func setBool(m *dynamicpb.Message, field string, v bool) {
	if v {
		m.Set(m.Descriptor().Fields().ByName(protoreflect.Name(field)), protoreflect.ValueOfBool(v))
	}
}
func getBool(m *dynamicpb.Message, field string) bool {
	return m.Get(m.Descriptor().Fields().ByName(protoreflect.Name(field))).Bool()
}

// --- Typed Protobuf v3 Messages (implementing proto.Message) ---

type HealthRequest struct{ dm *dynamicpb.Message }

func (x *HealthRequest) ensure() *dynamicpb.Message {
	if x.dm == nil {
		x.dm = newDynamic("HealthRequest")
	}
	return x.dm
}
func (x *HealthRequest) ProtoReflect() protoreflect.Message { return x.ensure().ProtoReflect() }

type HealthResponse struct{ dm *dynamicpb.Message }

func NewHealthResponse(st string, dbOK bool, subs int64) *HealthResponse {
	dm := newDynamic("HealthResponse")
	setStr(dm, "status", st)
	setBool(dm, "database_ok", dbOK)
	setI64(dm, "active_subscribers", subs)
	return &HealthResponse{dm: dm}
}
func (x *HealthResponse) ensure() *dynamicpb.Message {
	if x.dm == nil {
		x.dm = newDynamic("HealthResponse")
	}
	return x.dm
}
func (x *HealthResponse) ProtoReflect() protoreflect.Message { return x.ensure().ProtoReflect() }
func (x *HealthResponse) GetStatus() string                  { return getStr(x.ensure(), "status") }
func (x *HealthResponse) GetDatabaseOk() bool                { return getBool(x.ensure(), "database_ok") }
func (x *HealthResponse) GetActiveSubscribers() int64        { return getI64(x.ensure(), "active_subscribers") }

type ListAssembliesRequest struct{ dm *dynamicpb.Message }

func NewListAssembliesRequest(limit int32, statusFilter string) *ListAssembliesRequest {
	dm := newDynamic("ListAssembliesRequest")
	setI32(dm, "limit", limit)
	setStr(dm, "status_filter", statusFilter)
	return &ListAssembliesRequest{dm: dm}
}
func (x *ListAssembliesRequest) ensure() *dynamicpb.Message {
	if x.dm == nil {
		x.dm = newDynamic("ListAssembliesRequest")
	}
	return x.dm
}
func (x *ListAssembliesRequest) ProtoReflect() protoreflect.Message { return x.ensure().ProtoReflect() }
func (x *ListAssembliesRequest) GetLimit() int32                    { return getI32(x.ensure(), "limit") }
func (x *ListAssembliesRequest) GetStatusFilter() string            { return getStr(x.ensure(), "status_filter") }

type AssemblySummaryData struct {
	Id                string
	Slug              string
	Name              string
	Family            string
	Backend           string
	CurrentVersion    int32
	CurrentRevisionId string
	Status            string
}

type ListAssembliesResponse struct{ dm *dynamicpb.Message }

func NewListAssembliesResponse(items []AssemblySummaryData) *ListAssembliesResponse {
	dm := newDynamic("ListAssembliesResponse")
	list := dm.Mutable(dm.Descriptor().Fields().ByName("assemblies")).List()
	for _, it := range items {
		sub := newDynamic("AssemblySummary")
		setStr(sub, "id", it.Id)
		setStr(sub, "slug", it.Slug)
		setStr(sub, "name", it.Name)
		setStr(sub, "family", it.Family)
		setStr(sub, "backend", it.Backend)
		setI32(sub, "current_version", it.CurrentVersion)
		setStr(sub, "current_revision_id", it.CurrentRevisionId)
		setStr(sub, "status", it.Status)
		list.Append(protoreflect.ValueOfMessage(sub))
	}
	return &ListAssembliesResponse{dm: dm}
}
func (x *ListAssembliesResponse) ensure() *dynamicpb.Message {
	if x.dm == nil {
		x.dm = newDynamic("ListAssembliesResponse")
	}
	return x.dm
}
func (x *ListAssembliesResponse) ProtoReflect() protoreflect.Message { return x.ensure().ProtoReflect() }
func (x *ListAssembliesResponse) GetAssemblies() []AssemblySummaryData {
	list := x.ensure().Get(x.ensure().Descriptor().Fields().ByName("assemblies")).List()
	out := make([]AssemblySummaryData, 0, list.Len())
	for i := 0; i < list.Len(); i++ {
		sub := list.Get(i).Message().Interface().(*dynamicpb.Message)
		out = append(out, AssemblySummaryData{
			Id:                getStr(sub, "id"),
			Slug:              getStr(sub, "slug"),
			Name:              getStr(sub, "name"),
			Family:            getStr(sub, "family"),
			Backend:           getStr(sub, "backend"),
			CurrentVersion:    getI32(sub, "current_version"),
			CurrentRevisionId: getStr(sub, "current_revision_id"),
			Status:            getStr(sub, "status"),
		})
	}
	return out
}

type ImpactRequest struct{ dm *dynamicpb.Message }

func NewImpactRequest(assemblyID, componentKey string) *ImpactRequest {
	dm := newDynamic("ImpactRequest")
	setStr(dm, "assembly_id", assemblyID)
	setStr(dm, "component_key", componentKey)
	return &ImpactRequest{dm: dm}
}
func (x *ImpactRequest) ensure() *dynamicpb.Message {
	if x.dm == nil {
		x.dm = newDynamic("ImpactRequest")
	}
	return x.dm
}
func (x *ImpactRequest) ProtoReflect() protoreflect.Message { return x.ensure().ProtoReflect() }
func (x *ImpactRequest) GetAssemblyId() string              { return getStr(x.ensure(), "assembly_id") }
func (x *ImpactRequest) GetComponentKey() string            { return getStr(x.ensure(), "component_key") }

type ImpactNodeData struct {
	ComponentId    string
	ComponentKey   string
	ComponentName  string
	OwnerGroup     string
	Material       string
	Depth          int32
	ConstraintKind string
	MinClearanceMm float64
	ToleranceMm    float64
	ImpactPath     []string
	ViaParamsJson  string
}

type ImpactResponse struct{ dm *dynamicpb.Message }

func NewImpactResponse(assemblyID, originKey string, nodes []ImpactNodeData) *ImpactResponse {
	dm := newDynamic("ImpactResponse")
	setStr(dm, "assembly_id", assemblyID)
	setStr(dm, "origin_component_key", originKey)
	list := dm.Mutable(dm.Descriptor().Fields().ByName("impacted")).List()
	for _, n := range nodes {
		sub := newDynamic("ImpactNode")
		setStr(sub, "component_id", n.ComponentId)
		setStr(sub, "component_key", n.ComponentKey)
		setStr(sub, "component_name", n.ComponentName)
		setStr(sub, "owner_group", n.OwnerGroup)
		setStr(sub, "material", n.Material)
		setI32(sub, "depth", n.Depth)
		setStr(sub, "constraint_kind", n.ConstraintKind)
		setF64(sub, "min_clearance_mm", n.MinClearanceMm)
		setF64(sub, "tolerance_mm", n.ToleranceMm)
		pathList := sub.Mutable(sub.Descriptor().Fields().ByName("impact_path")).List()
		for _, p := range n.ImpactPath {
			pathList.Append(protoreflect.ValueOfString(p))
		}
		setStr(sub, "via_params_json", n.ViaParamsJson)
		list.Append(protoreflect.ValueOfMessage(sub))
	}
	return &ImpactResponse{dm: dm}
}
func (x *ImpactResponse) ensure() *dynamicpb.Message {
	if x.dm == nil {
		x.dm = newDynamic("ImpactResponse")
	}
	return x.dm
}
func (x *ImpactResponse) ProtoReflect() protoreflect.Message { return x.ensure().ProtoReflect() }
func (x *ImpactResponse) GetAssemblyId() string              { return getStr(x.ensure(), "assembly_id") }
func (x *ImpactResponse) GetOriginComponentKey() string      { return getStr(x.ensure(), "origin_component_key") }
func (x *ImpactResponse) GetImpacted() []ImpactNodeData {
	list := x.ensure().Get(x.ensure().Descriptor().Fields().ByName("impacted")).List()
	out := make([]ImpactNodeData, 0, list.Len())
	for i := 0; i < list.Len(); i++ {
		sub := list.Get(i).Message().Interface().(*dynamicpb.Message)
		pl := sub.Get(sub.Descriptor().Fields().ByName("impact_path")).List()
		path := make([]string, 0, pl.Len())
		for j := 0; j < pl.Len(); j++ {
			path = append(path, pl.Get(j).String())
		}
		out = append(out, ImpactNodeData{
			ComponentId:    getStr(sub, "component_id"),
			ComponentKey:   getStr(sub, "component_key"),
			ComponentName:  getStr(sub, "component_name"),
			OwnerGroup:     getStr(sub, "owner_group"),
			Material:       getStr(sub, "material"),
			Depth:          getI32(sub, "depth"),
			ConstraintKind: getStr(sub, "constraint_kind"),
			MinClearanceMm: getF64(sub, "min_clearance_mm"),
			ToleranceMm:    getF64(sub, "tolerance_mm"),
			ImpactPath:     path,
			ViaParamsJson:  getStr(sub, "via_params_json"),
		})
	}
	return out
}

type CommitRevisionRequest struct{ dm *dynamicpb.Message }

func NewCommitRevisionRequest(revID string, expectedVer int32, reviewer, comment string) *CommitRevisionRequest {
	dm := newDynamic("CommitRevisionRequest")
	setStr(dm, "revision_id", revID)
	setI32(dm, "expected_version", expectedVer)
	setStr(dm, "reviewer", reviewer)
	setStr(dm, "comment", comment)
	return &CommitRevisionRequest{dm: dm}
}
func (x *CommitRevisionRequest) ensure() *dynamicpb.Message {
	if x.dm == nil {
		x.dm = newDynamic("CommitRevisionRequest")
	}
	return x.dm
}
func (x *CommitRevisionRequest) ProtoReflect() protoreflect.Message { return x.ensure().ProtoReflect() }
func (x *CommitRevisionRequest) GetRevisionId() string              { return getStr(x.ensure(), "revision_id") }
func (x *CommitRevisionRequest) GetExpectedVersion() int32          { return getI32(x.ensure(), "expected_version") }
func (x *CommitRevisionRequest) GetReviewer() string                { return getStr(x.ensure(), "reviewer") }
func (x *CommitRevisionRequest) GetComment() string                 { return getStr(x.ensure(), "comment") }

type CommitRevisionResponse struct{ dm *dynamicpb.Message }

func NewCommitRevisionResponse(revID, asmID string, newVer int32, decID, auditID string, outboxID int64, committedAt string) *CommitRevisionResponse {
	dm := newDynamic("CommitRevisionResponse")
	setStr(dm, "revision_id", revID)
	setStr(dm, "assembly_id", asmID)
	setI32(dm, "new_version", newVer)
	setStr(dm, "decision_id", decID)
	setStr(dm, "audit_event_id", auditID)
	setI64(dm, "outbox_id", outboxID)
	setStr(dm, "committed_at", committedAt)
	return &CommitRevisionResponse{dm: dm}
}
func (x *CommitRevisionResponse) ensure() *dynamicpb.Message {
	if x.dm == nil {
		x.dm = newDynamic("CommitRevisionResponse")
	}
	return x.dm
}
func (x *CommitRevisionResponse) ProtoReflect() protoreflect.Message { return x.ensure().ProtoReflect() }
func (x *CommitRevisionResponse) GetRevisionId() string              { return getStr(x.ensure(), "revision_id") }
func (x *CommitRevisionResponse) GetAssemblyId() string              { return getStr(x.ensure(), "assembly_id") }
func (x *CommitRevisionResponse) GetNewVersion() int32               { return getI32(x.ensure(), "new_version") }
func (x *CommitRevisionResponse) GetOutboxId() int64                 { return getI64(x.ensure(), "outbox_id") }

type RestoreRevisionRequest struct{ dm *dynamicpb.Message }

func NewRestoreRevisionRequest(asmID, targetRevID, reviewer, comment string) *RestoreRevisionRequest {
	dm := newDynamic("RestoreRevisionRequest")
	setStr(dm, "assembly_id", asmID)
	setStr(dm, "target_revision_id", targetRevID)
	setStr(dm, "reviewer", reviewer)
	setStr(dm, "comment", comment)
	return &RestoreRevisionRequest{dm: dm}
}
func (x *RestoreRevisionRequest) ensure() *dynamicpb.Message {
	if x.dm == nil {
		x.dm = newDynamic("RestoreRevisionRequest")
	}
	return x.dm
}
func (x *RestoreRevisionRequest) ProtoReflect() protoreflect.Message { return x.ensure().ProtoReflect() }
func (x *RestoreRevisionRequest) GetAssemblyId() string              { return getStr(x.ensure(), "assembly_id") }
func (x *RestoreRevisionRequest) GetTargetRevisionId() string        { return getStr(x.ensure(), "target_revision_id") }
func (x *RestoreRevisionRequest) GetReviewer() string                { return getStr(x.ensure(), "reviewer") }
func (x *RestoreRevisionRequest) GetComment() string                 { return getStr(x.ensure(), "comment") }

type RestoreRevisionResponse struct{ dm *dynamicpb.Message }

func NewRestoreRevisionResponse(asmID, restoredID, prevID string, newVer int32, auditID string, outboxID int64) *RestoreRevisionResponse {
	dm := newDynamic("RestoreRevisionResponse")
	setStr(dm, "assembly_id", asmID)
	setStr(dm, "restored_revision_id", restoredID)
	setStr(dm, "previous_revision_id", prevID)
	setI32(dm, "new_version", newVer)
	setStr(dm, "audit_event_id", auditID)
	setI64(dm, "outbox_id", outboxID)
	return &RestoreRevisionResponse{dm: dm}
}
func (x *RestoreRevisionResponse) ensure() *dynamicpb.Message {
	if x.dm == nil {
		x.dm = newDynamic("RestoreRevisionResponse")
	}
	return x.dm
}
func (x *RestoreRevisionResponse) ProtoReflect() protoreflect.Message { return x.ensure().ProtoReflect() }
func (x *RestoreRevisionResponse) GetNewVersion() int32               { return getI32(x.ensure(), "new_version") }
func (x *RestoreRevisionResponse) GetRestoredRevisionId() string      { return getStr(x.ensure(), "restored_revision_id") }

type ExecuteChangeRequestMsg struct{ dm *dynamicpb.Message }

func NewExecuteChangeRequestMsg(crID, mode string, agents int32, backend string) *ExecuteChangeRequestMsg {
	dm := newDynamic("ExecuteChangeRequestMsg")
	setStr(dm, "change_request_id", crID)
	setStr(dm, "mode", mode)
	setI32(dm, "agent_count", agents)
	setStr(dm, "backend", backend)
	return &ExecuteChangeRequestMsg{dm: dm}
}
func (x *ExecuteChangeRequestMsg) ensure() *dynamicpb.Message {
	if x.dm == nil {
		x.dm = newDynamic("ExecuteChangeRequestMsg")
	}
	return x.dm
}
func (x *ExecuteChangeRequestMsg) ProtoReflect() protoreflect.Message { return x.ensure().ProtoReflect() }
func (x *ExecuteChangeRequestMsg) GetChangeRequestId() string         { return getStr(x.ensure(), "change_request_id") }
func (x *ExecuteChangeRequestMsg) GetMode() string                    { return getStr(x.ensure(), "mode") }
func (x *ExecuteChangeRequestMsg) GetAgentCount() int32               { return getI32(x.ensure(), "agent_count") }
func (x *ExecuteChangeRequestMsg) GetBackend() string                 { return getStr(x.ensure(), "backend") }

type ExecuteChangeResponse struct{ dm *dynamicpb.Message }

func NewExecuteChangeResponse(runID, crID, revID, st string, passed bool) *ExecuteChangeResponse {
	dm := newDynamic("ExecuteChangeResponse")
	setStr(dm, "execution_run_id", runID)
	setStr(dm, "change_request_id", crID)
	setStr(dm, "revision_id", revID)
	setStr(dm, "status", st)
	setBool(dm, "validation_passed", passed)
	return &ExecuteChangeResponse{dm: dm}
}
func (x *ExecuteChangeResponse) ensure() *dynamicpb.Message {
	if x.dm == nil {
		x.dm = newDynamic("ExecuteChangeResponse")
	}
	return x.dm
}
func (x *ExecuteChangeResponse) ProtoReflect() protoreflect.Message { return x.ensure().ProtoReflect() }
func (x *ExecuteChangeResponse) GetExecutionRunId() string          { return getStr(x.ensure(), "execution_run_id") }
func (x *ExecuteChangeResponse) GetRevisionId() string              { return getStr(x.ensure(), "revision_id") }
func (x *ExecuteChangeResponse) GetStatus() string                  { return getStr(x.ensure(), "status") }

type StreamEventsRequest struct{ dm *dynamicpb.Message }

func NewStreamEventsRequest(lastEventID int64, assemblyID string) *StreamEventsRequest {
	dm := newDynamic("StreamEventsRequest")
	setI64(dm, "last_event_id", lastEventID)
	setStr(dm, "assembly_id", assemblyID)
	return &StreamEventsRequest{dm: dm}
}
func (x *StreamEventsRequest) ensure() *dynamicpb.Message {
	if x.dm == nil {
		x.dm = newDynamic("StreamEventsRequest")
	}
	return x.dm
}
func (x *StreamEventsRequest) ProtoReflect() protoreflect.Message { return x.ensure().ProtoReflect() }
func (x *StreamEventsRequest) GetLastEventId() int64              { return getI64(x.ensure(), "last_event_id") }
func (x *StreamEventsRequest) GetAssemblyId() string              { return getStr(x.ensure(), "assembly_id") }

type ExchangeEventMsg struct{ dm *dynamicpb.Message }

func NewExchangeEventMsg(id int64, eventType, aggregateID, payloadJSON, createdAt string) *ExchangeEventMsg {
	dm := newDynamic("ExchangeEventMsg")
	setI64(dm, "id", id)
	setStr(dm, "event_type", eventType)
	setStr(dm, "aggregate_id", aggregateID)
	setStr(dm, "payload_json", payloadJSON)
	setStr(dm, "created_at", createdAt)
	return &ExchangeEventMsg{dm: dm}
}
func (x *ExchangeEventMsg) ensure() *dynamicpb.Message {
	if x.dm == nil {
		x.dm = newDynamic("ExchangeEventMsg")
	}
	return x.dm
}
func (x *ExchangeEventMsg) ProtoReflect() protoreflect.Message { return x.ensure().ProtoReflect() }
func (x *ExchangeEventMsg) GetId() int64                       { return getI64(x.ensure(), "id") }
func (x *ExchangeEventMsg) GetEventType() string               { return getStr(x.ensure(), "event_type") }
func (x *ExchangeEventMsg) GetAggregateId() string             { return getStr(x.ensure(), "aggregate_id") }
func (x *ExchangeEventMsg) GetPayloadJson() string             { return getStr(x.ensure(), "payload_json") }
func (x *ExchangeEventMsg) GetCreatedAt() string               { return getStr(x.ensure(), "created_at") }

// Compile-time verification all messages satisfy proto.Message
var (
	_ proto.Message = (*HealthRequest)(nil)
	_ proto.Message = (*HealthResponse)(nil)
	_ proto.Message = (*ListAssembliesRequest)(nil)
	_ proto.Message = (*ListAssembliesResponse)(nil)
	_ proto.Message = (*ImpactRequest)(nil)
	_ proto.Message = (*ImpactResponse)(nil)
	_ proto.Message = (*CommitRevisionRequest)(nil)
	_ proto.Message = (*CommitRevisionResponse)(nil)
	_ proto.Message = (*RestoreRevisionRequest)(nil)
	_ proto.Message = (*RestoreRevisionResponse)(nil)
	_ proto.Message = (*ExecuteChangeRequestMsg)(nil)
	_ proto.Message = (*ExecuteChangeResponse)(nil)
	_ proto.Message = (*StreamEventsRequest)(nil)
	_ proto.Message = (*ExchangeEventMsg)(nil)
)

// --- gRPC Server & Client Definitions ---

type ExchangeService_StreamEventsServer interface {
	Send(*ExchangeEventMsg) error
	grpc.ServerStream
}

type ExchangeService_StreamEventsClient interface {
	Recv() (*ExchangeEventMsg, error)
	grpc.ClientStream
}

type ExchangeServiceServer interface {
	Health(context.Context, *HealthRequest) (*HealthResponse, error)
	ListAssemblies(context.Context, *ListAssembliesRequest) (*ListAssembliesResponse, error)
	GetComponentImpact(context.Context, *ImpactRequest) (*ImpactResponse, error)
	CommitRevision(context.Context, *CommitRevisionRequest) (*CommitRevisionResponse, error)
	RestoreRevision(context.Context, *RestoreRevisionRequest) (*RestoreRevisionResponse, error)
	ExecuteChangeRequest(context.Context, *ExecuteChangeRequestMsg) (*ExecuteChangeResponse, error)
	StreamEvents(*StreamEventsRequest, ExchangeService_StreamEventsServer) error
}

type UnimplementedExchangeServiceServer struct{}

func (UnimplementedExchangeServiceServer) Health(context.Context, *HealthRequest) (*HealthResponse, error) {
	return nil, status.Errorf(codes.Unimplemented, "method Health not implemented")
}
func (UnimplementedExchangeServiceServer) ListAssemblies(context.Context, *ListAssembliesRequest) (*ListAssembliesResponse, error) {
	return nil, status.Errorf(codes.Unimplemented, "method ListAssemblies not implemented")
}
func (UnimplementedExchangeServiceServer) GetComponentImpact(context.Context, *ImpactRequest) (*ImpactResponse, error) {
	return nil, status.Errorf(codes.Unimplemented, "method GetComponentImpact not implemented")
}
func (UnimplementedExchangeServiceServer) CommitRevision(context.Context, *CommitRevisionRequest) (*CommitRevisionResponse, error) {
	return nil, status.Errorf(codes.Unimplemented, "method CommitRevision not implemented")
}
func (UnimplementedExchangeServiceServer) RestoreRevision(context.Context, *RestoreRevisionRequest) (*RestoreRevisionResponse, error) {
	return nil, status.Errorf(codes.Unimplemented, "method RestoreRevision not implemented")
}
func (UnimplementedExchangeServiceServer) ExecuteChangeRequest(context.Context, *ExecuteChangeRequestMsg) (*ExecuteChangeResponse, error) {
	return nil, status.Errorf(codes.Unimplemented, "method ExecuteChangeRequest not implemented")
}
func (UnimplementedExchangeServiceServer) StreamEvents(*StreamEventsRequest, ExchangeService_StreamEventsServer) error {
	return status.Errorf(codes.Unimplemented, "method StreamEvents not implemented")
}

type streamEventsServer struct{ grpc.ServerStream }

func (x *streamEventsServer) Send(m *ExchangeEventMsg) error { return x.ServerStream.SendMsg(m) }

type streamEventsClient struct{ grpc.ClientStream }

func (x *streamEventsClient) Recv() (*ExchangeEventMsg, error) {
	m := new(ExchangeEventMsg)
	if err := x.ClientStream.RecvMsg(m); err != nil {
		return nil, err
	}
	return m, nil
}

func RegisterExchangeServiceServer(s grpc.ServiceRegistrar, srv ExchangeServiceServer) {
	s.RegisterService(&ExchangeService_ServiceDesc, srv)
}

var ExchangeService_ServiceDesc = grpc.ServiceDesc{
	ServiceName: ServiceName,
	HandlerType: (*ExchangeServiceServer)(nil),
	Methods: []grpc.MethodDesc{
		{
			MethodName: "Health",
			Handler: func(srv any, ctx context.Context, dec func(any) error, interceptor grpc.UnaryServerInterceptor) (any, error) {
				in := new(HealthRequest)
				if err := dec(in); err != nil {
					return nil, err
				}
				if interceptor == nil {
					return srv.(ExchangeServiceServer).Health(ctx, in)
				}
				return interceptor(ctx, in, &grpc.UnaryServerInfo{Server: srv, FullMethod: "/" + ServiceName + "/Health"}, func(ctx context.Context, req any) (any, error) {
					return srv.(ExchangeServiceServer).Health(ctx, req.(*HealthRequest))
				})
			},
		},
		{
			MethodName: "ListAssemblies",
			Handler: func(srv any, ctx context.Context, dec func(any) error, interceptor grpc.UnaryServerInterceptor) (any, error) {
				in := new(ListAssembliesRequest)
				if err := dec(in); err != nil {
					return nil, err
				}
				if interceptor == nil {
					return srv.(ExchangeServiceServer).ListAssemblies(ctx, in)
				}
				return interceptor(ctx, in, &grpc.UnaryServerInfo{Server: srv, FullMethod: "/" + ServiceName + "/ListAssemblies"}, func(ctx context.Context, req any) (any, error) {
					return srv.(ExchangeServiceServer).ListAssemblies(ctx, req.(*ListAssembliesRequest))
				})
			},
		},
		{
			MethodName: "GetComponentImpact",
			Handler: func(srv any, ctx context.Context, dec func(any) error, interceptor grpc.UnaryServerInterceptor) (any, error) {
				in := new(ImpactRequest)
				if err := dec(in); err != nil {
					return nil, err
				}
				if interceptor == nil {
					return srv.(ExchangeServiceServer).GetComponentImpact(ctx, in)
				}
				return interceptor(ctx, in, &grpc.UnaryServerInfo{Server: srv, FullMethod: "/" + ServiceName + "/GetComponentImpact"}, func(ctx context.Context, req any) (any, error) {
					return srv.(ExchangeServiceServer).GetComponentImpact(ctx, req.(*ImpactRequest))
				})
			},
		},
		{
			MethodName: "CommitRevision",
			Handler: func(srv any, ctx context.Context, dec func(any) error, interceptor grpc.UnaryServerInterceptor) (any, error) {
				in := new(CommitRevisionRequest)
				if err := dec(in); err != nil {
					return nil, err
				}
				if interceptor == nil {
					return srv.(ExchangeServiceServer).CommitRevision(ctx, in)
				}
				return interceptor(ctx, in, &grpc.UnaryServerInfo{Server: srv, FullMethod: "/" + ServiceName + "/CommitRevision"}, func(ctx context.Context, req any) (any, error) {
					return srv.(ExchangeServiceServer).CommitRevision(ctx, req.(*CommitRevisionRequest))
				})
			},
		},
		{
			MethodName: "RestoreRevision",
			Handler: func(srv any, ctx context.Context, dec func(any) error, interceptor grpc.UnaryServerInterceptor) (any, error) {
				in := new(RestoreRevisionRequest)
				if err := dec(in); err != nil {
					return nil, err
				}
				if interceptor == nil {
					return srv.(ExchangeServiceServer).RestoreRevision(ctx, in)
				}
				return interceptor(ctx, in, &grpc.UnaryServerInfo{Server: srv, FullMethod: "/" + ServiceName + "/RestoreRevision"}, func(ctx context.Context, req any) (any, error) {
					return srv.(ExchangeServiceServer).RestoreRevision(ctx, req.(*RestoreRevisionRequest))
				})
			},
		},
		{
			MethodName: "ExecuteChangeRequest",
			Handler: func(srv any, ctx context.Context, dec func(any) error, interceptor grpc.UnaryServerInterceptor) (any, error) {
				in := new(ExecuteChangeRequestMsg)
				if err := dec(in); err != nil {
					return nil, err
				}
				if interceptor == nil {
					return srv.(ExchangeServiceServer).ExecuteChangeRequest(ctx, in)
				}
				return interceptor(ctx, in, &grpc.UnaryServerInfo{Server: srv, FullMethod: "/" + ServiceName + "/ExecuteChangeRequest"}, func(ctx context.Context, req any) (any, error) {
					return srv.(ExchangeServiceServer).ExecuteChangeRequest(ctx, req.(*ExecuteChangeRequestMsg))
				})
			},
		},
	},
	Streams: []grpc.StreamDesc{
		{
			StreamName:    "StreamEvents",
			ServerStreams: true,
			Handler: func(srv any, stream grpc.ServerStream) error {
				m := new(StreamEventsRequest)
				if err := stream.RecvMsg(m); err != nil {
					return err
				}
				return srv.(ExchangeServiceServer).StreamEvents(m, &streamEventsServer{stream})
			},
		},
	},
	Metadata: "exchange.proto",
}

// Client stub
type ExchangeServiceClient interface {
	Health(ctx context.Context, in *HealthRequest, opts ...grpc.CallOption) (*HealthResponse, error)
	ListAssemblies(ctx context.Context, in *ListAssembliesRequest, opts ...grpc.CallOption) (*ListAssembliesResponse, error)
	GetComponentImpact(ctx context.Context, in *ImpactRequest, opts ...grpc.CallOption) (*ImpactResponse, error)
	CommitRevision(ctx context.Context, in *CommitRevisionRequest, opts ...grpc.CallOption) (*CommitRevisionResponse, error)
	RestoreRevision(ctx context.Context, in *RestoreRevisionRequest, opts ...grpc.CallOption) (*RestoreRevisionResponse, error)
	ExecuteChangeRequest(ctx context.Context, in *ExecuteChangeRequestMsg, opts ...grpc.CallOption) (*ExecuteChangeResponse, error)
	StreamEvents(ctx context.Context, in *StreamEventsRequest, opts ...grpc.CallOption) (ExchangeService_StreamEventsClient, error)
}

type exchangeServiceClient struct{ cc grpc.ClientConnInterface }

func NewExchangeServiceClient(cc grpc.ClientConnInterface) ExchangeServiceClient {
	return &exchangeServiceClient{cc: cc}
}

func (c *exchangeServiceClient) Health(ctx context.Context, in *HealthRequest, opts ...grpc.CallOption) (*HealthResponse, error) {
	out := new(HealthResponse)
	err := c.cc.Invoke(ctx, "/"+ServiceName+"/Health", in, out, opts...)
	return out, err
}
func (c *exchangeServiceClient) ListAssemblies(ctx context.Context, in *ListAssembliesRequest, opts ...grpc.CallOption) (*ListAssembliesResponse, error) {
	out := new(ListAssembliesResponse)
	err := c.cc.Invoke(ctx, "/"+ServiceName+"/ListAssemblies", in, out, opts...)
	return out, err
}
func (c *exchangeServiceClient) GetComponentImpact(ctx context.Context, in *ImpactRequest, opts ...grpc.CallOption) (*ImpactResponse, error) {
	out := new(ImpactResponse)
	err := c.cc.Invoke(ctx, "/"+ServiceName+"/GetComponentImpact", in, out, opts...)
	return out, err
}
func (c *exchangeServiceClient) CommitRevision(ctx context.Context, in *CommitRevisionRequest, opts ...grpc.CallOption) (*CommitRevisionResponse, error) {
	out := new(CommitRevisionResponse)
	err := c.cc.Invoke(ctx, "/"+ServiceName+"/CommitRevision", in, out, opts...)
	return out, err
}
func (c *exchangeServiceClient) RestoreRevision(ctx context.Context, in *RestoreRevisionRequest, opts ...grpc.CallOption) (*RestoreRevisionResponse, error) {
	out := new(RestoreRevisionResponse)
	err := c.cc.Invoke(ctx, "/"+ServiceName+"/RestoreRevision", in, out, opts...)
	return out, err
}
func (c *exchangeServiceClient) ExecuteChangeRequest(ctx context.Context, in *ExecuteChangeRequestMsg, opts ...grpc.CallOption) (*ExecuteChangeResponse, error) {
	out := new(ExecuteChangeResponse)
	err := c.cc.Invoke(ctx, "/"+ServiceName+"/ExecuteChangeRequest", in, out, opts...)
	return out, err
}
func (c *exchangeServiceClient) StreamEvents(ctx context.Context, in *StreamEventsRequest, opts ...grpc.CallOption) (ExchangeService_StreamEventsClient, error) {
	stream, err := c.cc.NewStream(ctx, &ExchangeService_ServiceDesc.Streams[0], "/"+ServiceName+"/StreamEvents", opts...)
	if err != nil {
		return nil, err
	}
	if err := stream.SendMsg(in); err != nil {
		return nil, err
	}
	if err := stream.CloseSend(); err != nil {
		return nil, err
	}
	return &streamEventsClient{stream}, nil
}
